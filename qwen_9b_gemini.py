#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Qwen3.5-9B Windows双卡4090 BF16非思考：10项具象经营信号提取（微证据 + 4档评级 + 连续概率因子）。

核心特性：
1. 两张卡进程级隔离（独立 CUDA_VISIBLE_DEVICES 与 Triton 缓存目录），适配 Windows WDDM 双 4090。
2. FSM 有限状态机受限解码：100% 保证输出符合 `题号|事实依据|P/Z/N/U` 格式，零解析失败。
3. 在评级位直接提取 [P, Z, N, U] 原始 Logits 的 Softmax 概率，同步生成连续型预期差因子 prob_score = P(P) - P(N)。
4. 支持 --mode evidence（默认，提取不超15字原文依据防幻觉）与 --mode scores_only（极速纯打分，仅约41 Token/篇）。
5. 按文本长度降序（LPT）动态预取调度；跑完自动汇总导出可直接用于量化回测的 Parquet 面板宽表。

环境检查：python qwen35_dual_scores10.py --check-env
先试跑4篇：python qwen35_dual_scores10.py --limit 4
正式运行：python qwen35_dual_scores10.py
极速纯打分模式：python qwen35_dual_scores10.py --mode scores_only
"""

import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import multiprocessing as mp
import os
from pathlib import Path
import queue
import sys
import time
import traceback
import warnings

ROOT = Path(__file__).resolve().parent
MODEL_PATH = Path(r"D:\yrx\models\Qwen3.5-9B")
INPUT_PARQUET = Path(r"D:\yrx\公司文本数据 讨论+问答\text_corpus\2001.parquet")
PROMPT_FILE = None
OUTPUT_DIR = None  # 默认按输入文件名自动生成，也可通过 --output 显式指定

PHYSICAL_GPU_ID = 0
LOCAL_GPU_ID = 0
GPU_IDS = (0, 1)
CPU_THREADS = max(1, min(4, (os.cpu_count() or 8) // 4))

ITEM_COUNT = 10
OUTPUT_MODE = "evidence"  # "evidence" 或 "scores_only"
MAX_EVIDENCE_TOKENS = 20  # 约15~22个汉字上限，超出自动闭合进入评级位
ATTN_NAME = "sdpa"
QUERY_CHUNK_SIZE = 512
ATTENTION_STATS = {}
ENABLE_THINKING = False
DEFAULT_MATERIAL_TYPE = "mda"
SCHEMA_VERSION = "mda10-pznu-prob-v1"

MODEL_CONTEXT_LIMIT = 32768
MAX_INPUT_TOKENS = 30000
ALLOW_TRUNCATION = False
SAVE_MARKDOWN = False
STOP_ON_ERROR = True

DEFAULT_PROMPT = r"""任务：仅依据输入的公司定期报告（管理层讨论与分析）或业绩交流文本，逐一回答以下10个具体经营问题。禁止使用任何外部知识或事后信息。

【评判铁律】
1. 只认事实与数据：仅采信报告期内已发生的实际数据、订单、销量、价格、产能与客户进展（第10题除外）。空洞口号、远期愿景、无数据支撑的“行业领先”及宏观行业套话一律视为无效信息，直接判U。
2. 独立作答：严格按每题指定的单一具体对象判断，禁止因公司整体盈利或亏损而跨题连带打分。

【选项定义（仅限输出这4个字母之一）】
- P（+1）：有具体事实或数据表明该项向好、增长或有利（按各题括号内P标准）。
- Z（ 0）：有具体事实表明该项保持平稳、常规，或正负因素大致相抵。
- N（-1）：有具体事实或数据表明该项恶化、下滑或不利（按各题括号内N标准）。
- U（null）：文本未提及该具体事项，或因行业属性天然不存在该事项（如纯软件服务无实物原材料与产成品库存）；缺证据必须判U，严禁默认判Z。

【10个具体经营问题】
1. 订单储备：公司新签订单金额、中标合同或期末在手订单（含预收货款/合同负债）变化如何？（订单饱满增长给P；平稳给Z；订单减少/取消/延期给N）
2. 产品销量：公司核心产品的实物销售数量（服务业看业务量/客流量/付费用户数）变化如何？（销量增长给P；持平给Z；销量下滑给N）
3. 销售单价：公司主要产品或服务的销售单价（或客单价/收费标准）变化如何？（成功提价给P；单价稳定给Z；降价促销或陷入价格战给N）
4. 采购成本：公司主要原材料、能源或核心零部件的采购单价变化如何？（采购降价/成本压力缓解给P；价格平稳给Z；采购涨价挤压毛利给N）
5. 新品放量：公司新推出的产品、升级换代产品或高毛利新业务是否已带来实质收入增长？（新品快速放量/收入占比提升给P；常规推进给Z；研发转化受阻/销售不及预期给N）
6. 客户与出海：公司在切入头部大客户供应链或开拓海外/新区域市场上的实际进展如何？（新增标杆客户/海外收入高增给P；客户与区域稳定给Z；大客户流失砍单或拓展受阻给N）
7. 产能与投产：公司现有产线的产能利用率（开工负荷）及新建/募投/技改项目的投产进度如何？（满负荷生产/新项目顺利达产给P；开工与建设正常给Z；产能严重闲置/项目延期停滞给N）
8. 库存状态：公司自身产成品及下游经销商渠道的库存消化情况如何？（去库顺畅/库存良性偏低给P；库存周转正常给Z；产品滞销积压/渠道高企/计提大额存货跌价给N）
9. 客户回款：下游客户的货款结算速度及应收账款账龄/坏账情况如何？（回款加速/现款结算增加给P；账期与回款正常给Z；回款拖欠放缓/账龄恶化/大额坏账给N）
10. 下期预期：剔除宏观与行业套话后，管理层对下一阶段（下半年或下一年度）公司自身订单与经营业绩的明确预期如何？（明确预计自身业务增长改善给P；预计平稳给Z；提示自身业绩承压或需求疲软给N）

【输出格式】
严格输出10行，依次对应第1至10题；禁止输出表头、解释或Markdown符号。
每行格式：题号|不超15字的原文核心事实依据（判U时固定只写“无”）|选项字母

输出示例：
1|期末在手订单32亿元，同比增28%|P
2|主力设备出货量同比增长15%|P
3|受市场竞争影响产品均价下调约5%|N
4|大宗钢材及核心部件采购价回落|P
5|新一代高端机型营收占比突破20%|P
6|海外营收增45%，切入欧洲头部客户|P
7|无|U
8|终端动销放缓，渠道库存周期拉长|N
9|部分项目结算拉长，回款有所放缓|N
10|预计下半年新产线投产带动订单增长|P
"""

SCORES_ONLY_FORMAT_SUFFIX = r"""【输出格式】
严格输出10行，依次对应第1至10题；不输出事实依据、解释或Markdown符号。
每行格式：题号|选项字母（仅限 P / Z / N / U）

输出示例：
1|P
2|P
3|N
4|P
5|P
6|P
7|U
8|N
9|N
10|P
"""

ITEM_NAMES = (
    "订单储备",
    "产品销量",
    "销售单价",
    "采购成本",
    "新品放量",
    "客户与出海",
    "产能与投产",
    "库存状态",
    "客户回款",
    "下期预期",
)

CODE_ORDER = ("P", "Z", "N", "U")
SCORE_CODES = {
    "P": (1, "正向"),
    "Z": (0, "中性"),
    "N": (-1, "负向"),
    "U": (None, "未提及或不适用"),
}

MATERIAL_LABELS = {
    "mda": "定期报告·管理层讨论与分析",
    "qa": "业绩说明会与投资者问答",
    "combined": "管理层讨论与业绩交流综合材料",
}

# 延迟在子进程设置完环境变量后再导入 torch
torch = None


def max_new_tokens_for_mode(mode: str) -> int:
    if mode == "scores_only":
        return 48
    return ITEM_COUNT * (MAX_EVIDENCE_TOKENS + 6) + 8  # 默认 268，充足覆盖10行状态机闭合


def build_system_prompt(raw_prompt: str, mode: str) -> str:
    text = raw_prompt.strip()
    if mode == "scores_only" and "【输出格式】" in text:
        head = text.split("【输出格式】", 1)[0].rstrip()
        return f"{head}\n\n{SCORES_ONLY_FORMAT_SUFFIX.strip()}"
    return text


def atomic_text(path: Path, content: str):
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(content, encoding="utf-8")
    os.replace(temp, path)


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def require_text(value, field: str):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空字符串")


def format_user_prompt(row: dict, material_type: str, text: str, comparison: str | None) -> str:
    """去实体名称与年份（防止模型通过股票代码认出未来牛股产生前视偏差），去JSON转义膨胀。"""
    report_type = str(row.get("report_type") or "").strip()
    period_hint = ""
    report_period = str(row.get("report_period") or "")
    if not report_type:
        if "06-30" in report_period or "0630" in report_period or "中报" in report_period or "半年" in report_period:
            period_hint = "半年报"
        elif "12-31" in report_period or "1231" in report_period or "年报" in report_period:
            period_hint = "年报"
    header = MATERIAL_LABELS.get(material_type, material_type)
    if report_type or period_hint:
        header = f"{header}（{report_type or period_hint}）"
    parts = [f"【材料类型】{header}", "【正文内容】", text.strip()]
    if comparison and comparison.strip():
        parts.extend(["", "【上期对照材料】", comparison.strip()])
    return "\n".join(parts)


def make_task(row: dict, row_number: int, system_text: str, signature: str) -> dict:
    text = row.get("text")
    require_text(text, "text")
    if row.get("decode_error") is True:
        raise ValueError("源数据 decode_error=true，须先检查解码")
    material_type = row.get("material_type") or DEFAULT_MATERIAL_TYPE
    if material_type not in ("mda", "qa", "combined"):
        raise ValueError("material_type 须为 mda/qa/combined")
    comparison = row.get("comparison_text")
    if comparison is not None and not isinstance(comparison, str):
        raise ValueError("comparison_text 须为字符串或 null")
    has_comparison = bool(comparison and comparison.strip())

    source = {key: value for key, value in row.items() if key not in ("text", "comparison_text")}
    source.update(
        input_parquet=str(INPUT_PARQUET),
        parquet_row=row_number,
        actual_text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        comparison_text_sha256=hashlib.sha256(comparison.encode("utf-8")).hexdigest() if has_comparison else None,
        material_type=material_type,
    )
    fingerprint = digest({"source": source, "signature": signature})
    doc_id = f"P{row_number:07d}_{fingerprint[:16]}"
    user_content = format_user_prompt(row, material_type, text, comparison if has_comparison else None)

    return {
        "task_id": doc_id,
        "source": source,
        "fingerprint": fingerprint,
        "char_length": len(user_content),
        "messages": [
            {"role": "system", "content": system_text},
            {"role": "user", "content": user_content},
        ],
    }


def build_fsm_resources(tokenizer, vocab_size: int, eos_ids, device: str) -> dict:
    """在每个GPU进程启动时预构建一次有限状态机词表掩码（耗时约0.15秒）。"""
    single_tokens = {}
    for sym in (*CODE_ORDER, "|", "\n"):
        ids = tokenizer.encode(sym, add_special_tokens=False)
        if len(ids) != 1 or tokenizer.decode(ids, skip_special_tokens=False) != sym:
            raise RuntimeError(f"当前 Tokenizer 无法用单 Token 精确表示 {sym!r}，无法启用受限状态机")
        single_tokens[sym] = ids[0]

    if isinstance(eos_ids, (list, tuple, set)):
        eos_list = [int(x) for x in eos_ids if x is not None]
    elif isinstance(eos_ids, int):
        eos_list = [eos_ids]
    else:
        eos_list = [int(tokenizer.eos_token_id)] if tokenizer.eos_token_id is not None else []
    if not eos_list:
        raise RuntimeError("模型缺少合法 EOS token ID")
    primary_eos = eos_list[0]

    prefixes = [tokenizer.encode(f"{idx}|", add_special_tokens=False) for idx in range(1, ITEM_COUNT + 1)]
    if any(not p for p in prefixes):
        raise RuntimeError("题号前缀编码异常")

    tok_len = min(len(tokenizer), vocab_size)
    decoded = tokenizer.batch_decode([[i] for i in range(tok_len)], skip_special_tokens=False)
    special_ids = set(tokenizer.all_special_ids) | set(eos_list)
    pipe_id = single_tokens["|"]

    ev_first_cpu = torch.zeros(vocab_size, dtype=torch.bool)
    for idx, piece in enumerate(decoded):
        if idx in special_ids or idx == pipe_id or not piece:
            continue
        # 屏蔽换行、回车、制表符、半角/全角竖线及ASCII控制字符，防止破坏 `题号|依据|代码` 单行结构
        if any(ch in piece for ch in ("\n", "\r", "|", "｜", "\t", "\x00")) or any(ord(ch) < 32 for ch in piece):
            continue
        if not piece.strip():
            continue
        ev_first_cpu[idx] = True

    ev_cont_cpu = ev_first_cpu.clone()
    # 续写阶段允许正常空格和闭合竖线 `|`
    for idx, piece in enumerate(decoded):
        if idx not in special_ids and piece and piece in (" ", "  "):
            ev_cont_cpu[idx] = True
    ev_cont_cpu[pipe_id] = True

    return {
        "prefixes": prefixes,
        "pipe_id": pipe_id,
        "nl_id": single_tokens["\n"],
        "eos_id": primary_eos,
        "eos_set": set(eos_list),
        "code_ids": [single_tokens[c] for c in CODE_ORDER],
        "code_ids_tensor": torch.tensor([single_tokens[c] for c in CODE_ORDER], dtype=torch.long, device=device),
        "ev_first_mask": ev_first_cpu.to(device, non_blocking=True),
        "ev_cont_mask": ev_cont_cpu.to(device, non_blocking=True),
    }


def make_logits_processor(fsm: dict, prompt_length: int, mode: str):
    """构造单篇文档的有限状态机 LogitsProcessor，同时捕获10个评级位的精确概率分布。"""
    from transformers import LogitsProcessor, LogitsProcessorList

    class StructuredTenItemProcessor(LogitsProcessor):
        def __init__(self):
            self.item_idx = 0
            self.phase = "PREFIX"  # PREFIX -> (EVIDENCE) -> CODE -> SEP -> DONE
            self.prefix_pos = 0
            self.ev_len = 0
            self.item_probs: list[dict[str, float]] = []

        def _advance_from_last_token(self, prev_tok: int):
            if self.phase == "PREFIX":
                self.prefix_pos += 1
                if self.prefix_pos >= len(fsm["prefixes"][self.item_idx]):
                    if mode == "scores_only":
                        self.phase = "CODE"
                    else:
                        self.phase = "EVIDENCE"
                        self.ev_len = 0
            elif self.phase == "EVIDENCE":
                if prev_tok == fsm["pipe_id"]:
                    self.phase = "CODE"
                else:
                    self.ev_len += 1
            elif self.phase == "CODE":
                self.phase = "SEP"
            elif self.phase == "SEP":
                if self.item_idx + 1 >= ITEM_COUNT:
                    self.phase = "DONE"
                else:
                    self.item_idx += 1
                    self.phase = "PREFIX"
                    self.prefix_pos = 0
                    self.ev_len = 0

        def __call__(self, input_ids, scores):
            gen_steps = input_ids.shape[-1] - prompt_length
            if gen_steps > 0:
                self._advance_from_last_token(int(input_ids[0, -1].item()))

            if self.phase == "PREFIX":
                target_id = fsm["prefixes"][self.item_idx][self.prefix_pos]
                masked = torch.full_like(scores, float("-inf"))
                masked[:, target_id] = 0.0
                return masked

            if self.phase == "EVIDENCE":
                if self.ev_len == 0:
                    return scores.masked_fill(~fsm["ev_first_mask"], float("-inf"))
                if self.ev_len >= MAX_EVIDENCE_TOKENS:
                    masked = torch.full_like(scores, float("-inf"))
                    masked[:, fsm["pipe_id"]] = 0.0
                    return masked
                return scores.masked_fill(~fsm["ev_cont_mask"], float("-inf"))

            if self.phase == "CODE":
                raw_code_logits = scores[0, fsm["code_ids_tensor"]].float()
                probs = torch.softmax(raw_code_logits, dim=-1).detach().cpu().tolist()
                self.item_probs.append({code: round(float(p), 6) for code, p in zip(CODE_ORDER, probs)})
                masked = torch.full_like(scores, float("-inf"))
                masked[:, fsm["code_ids_tensor"]] = scores[:, fsm["code_ids_tensor"]]
                return masked

            if self.phase == "SEP":
                target_id = fsm["eos_id"] if (self.item_idx + 1 >= ITEM_COUNT) else fsm["nl_id"]
                masked = torch.full_like(scores, float("-inf"))
                masked[:, target_id] = 0.0
                return masked

            masked = torch.full_like(scores, float("-inf"))
            masked[:, fsm["eos_id"]] = 0.0
            return masked

    proc = StructuredTenItemProcessor()
    return proc, LogitsProcessorList([proc])


def validate_output(data: dict, task: dict, expected_mode: str | None = None) -> dict:
    if not isinstance(data, dict) or data.get("doc_id") != task["task_id"] or data.get("status") != "ok":
        raise ValueError("评分结果的文档ID或状态无效")
    if expected_mode and data.get("output_mode") != expected_mode:
        raise ValueError("输出模式与当前运行配置不一致")
    items = data.get("items")
    if not isinstance(items, list) or len(items) != ITEM_COUNT:
        raise ValueError("评分结果必须恰好10项")
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict) or type(item.get("id")) is not int or item["id"] != number:
            raise ValueError("评分项目编号不完整")
        code = item.get("code")
        if not isinstance(code, str) or code not in SCORE_CODES:
            raise ValueError(f"非法评分代码：{code!r}")
        score, state = SCORE_CODES[code]
        if "score" not in item or item["score"] != score or item.get("assessment_status") != state:
            raise ValueError("评分与状态映射不一致")
        if score is not None and type(item["score"]) is not int:
            raise ValueError("分数须为整数")
        probs = item.get("probs")
        if not isinstance(probs, dict) or any(c not in probs for c in CODE_ORDER):
            raise ValueError("缺少4档概率分布 probs")
        if not isinstance(item.get("prob_score"), (int, float)):
            raise ValueError("缺少连续概率得分 prob_score")
        item["name"] = ITEM_NAMES[number - 1]
    data["schema_version"] = SCHEMA_VERSION
    data["item_count"] = ITEM_COUNT
    return data


def parse_answer(answer: str, task: dict, item_probs: list[dict[str, float]], mode: str) -> dict:
    lines = [ln.strip() for ln in answer.strip().splitlines() if ln.strip()]
    if len(lines) != ITEM_COUNT or len(item_probs) != ITEM_COUNT:
        raise ValueError(f"输出行数({len(lines)})或概率记录数({len(item_probs)})不等于{ITEM_COUNT}")

    items = []
    discrete_non_null = []
    prob_scores = []

    for number, (line, probs) in enumerate(zip(lines, item_probs), 1):
        parts = line.split("|")
        if mode == "scores_only":
            if len(parts) != 2:
                raise ValueError(f"第{number}行格式异常：{line!r}")
            idx_str, code = parts[0].strip(), parts[1].strip().upper()
            evidence = None
        else:
            if len(parts) != 3:
                raise ValueError(f"第{number}行格式异常：{line!r}")
            idx_str, raw_ev, code = parts[0].strip(), parts[1], parts[2].strip().upper()
            evidence = raw_ev.replace("\ufffd", "").strip() or "无"

        if idx_str != str(number) or code not in SCORE_CODES:
            raise ValueError(f"第{number}行题号或选项非法：{line!r}")

        score, state = SCORE_CODES[code]
        p_pos, p_neg, p_unk = probs["P"], probs["N"], probs["U"]
        prob_score = round(p_pos - p_neg, 6)
        known_mass = 1.0 - p_unk
        cond_score = round((p_pos - p_neg) / known_mass, 6) if known_mass >= 0.05 else None

        if score is not None:
            discrete_non_null.append(score)
        prob_scores.append(prob_score)

        items.append({
            "id": number,
            "name": ITEM_NAMES[number - 1],
            "code": code,
            "score": score,
            "prob_score": prob_score,
            "cond_score": cond_score,
            "probs": probs,
            "evidence": evidence,
            "assessment_status": state,
        })

    disclosed_count = len(discrete_non_null)
    agg = {
        "disclosed_count": disclosed_count,
        "sum_discrete_score": sum(discrete_non_null) if discrete_non_null else None,
        "mean_discrete_score": round(sum(discrete_non_null) / disclosed_count, 6) if disclosed_count else None,
        "sum_prob_score": round(sum(prob_scores), 6),
        "mean_prob_score": round(sum(prob_scores) / ITEM_COUNT, 6),
    }

    payload = {
        "doc_id": task["task_id"],
        "status": "ok",
        "output_mode": mode,
        "summary_factors": agg,
        "items": items,
    }
    return validate_output(payload, task, expected_mode=mode)


def render_report(data: dict) -> str:
    lines = [
        f"# {data['doc_id']} 经营信号评估结果",
        "",
        "| 题号 | 维度 | 代码 | 离散分 | 连续概率分 E[S] | P(正向) | P(负向) | P(未知) | 原文依据 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for item in data["items"]:
        score_str = "null" if item["score"] is None else f"{item['score']:+d}"
        ev = item.get("evidence") or "-"
        p = item["probs"]
        lines.append(
            f"| {item['id']} | {item['name']} | {item['code']} | {score_str} | "
            f"{item['prob_score']:+.4f} | {p['P']:.3f} | {p['N']:.3f} | {p['U']:.3f} | {ev} |"
        )
    return "\n".join(lines) + "\n"


def completed(task: dict, output_dir: Path, mode: str) -> bool:
    path = output_dir / f"{task['task_id']}.json"
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            return False
        if not isinstance(data.get("_run"), dict) or data["_run"].get("fingerprint") != task["fingerprint"]:
            return False
        validate_output(data, task, expected_mode=mode)
        if SAVE_MARKDOWN:
            report_path = path.with_suffix(".md")
            if not report_path.is_file():
                atomic_text(report_path, render_report(data))
        return True
    except (ValueError, OSError, KeyError):
        return False


def load_tasks(limit: int, rejected_log: Path, mode: str):
    import pyarrow.parquet as pq

    if not INPUT_PARQUET.is_file():
        raise FileNotFoundError(f"找不到 Parquet：{INPUT_PARQUET}")
    raw_prompt = PROMPT_FILE.read_text(encoding="utf-8-sig") if (PROMPT_FILE and PROMPT_FILE.is_file()) else DEFAULT_PROMPT
    system_text = build_system_prompt(raw_prompt, mode)
    if not system_text:
        raise ValueError("提示词为空")

    parquet = pq.ParquetFile(INPUT_PARQUET)
    if "text" not in parquet.schema_arrow.names:
        raise ValueError("Parquet 缺少 text 列")

    max_new = max_new_tokens_for_mode(mode)
    signature = digest({
        "prompt": system_text,
        "model": str(MODEL_PATH),
        "context": MODEL_CONTEXT_LIMIT,
        "input": MAX_INPUT_TOKENS,
        "output": max_new,
        "truncate": ALLOW_TRUNCATION,
        "attention": ATTN_NAME,
        "schema_version": SCHEMA_VERSION,
        "material_type": DEFAULT_MATERIAL_TYPE,
        "output_mode": mode,
        "max_evidence_tokens": MAX_EVIDENCE_TOKENS if mode == "evidence" else 0,
        "dtype": "bfloat16",
        "enable_thinking": ENABLE_THINKING,
        "generation": "fsm_greedy_with_logprobs",
        "runner_version": "qwen35-dual4090-pznu-v3",
    })

    tasks = []
    seen = skipped = rejected = 0
    with rejected_log.open("w", encoding="utf-8") as log:
        for batch in parquet.iter_batches(batch_size=128):
            for row in batch.to_pylist():
                seen += 1
                try:
                    task = make_task(row, seen, system_text, signature)
                except ValueError as exc:
                    rejected += 1
                    log.write(json.dumps({
                        "parquet_row": seen,
                        "stock_code": row.get("stock_code"),
                        "report_period": row.get("report_period"),
                        "error": str(exc),
                    }, ensure_ascii=False, default=str) + "\n")
                    continue
                if completed(task, OUTPUT_DIR, mode):
                    skipped += 1
                    continue
                tasks.append(task)
                if limit and len(tasks) >= limit:
                    break
            if limit and len(tasks) >= limit:
                break

    # 按字符长度降序调度（LPT）：首轮直接验证峰值显存水位、固化显存池避免碎片，并消除收尾长文拖尾等待
    tasks.sort(key=lambda t: t["char_length"], reverse=True)

    if limit and len(tasks) >= limit:
        print(f"试跑限制：本次只处理 {len(tasks)} 篇未完成文档（已按长度降序排列）。")
        print(f"已扫描 {seen} 行；跳过已完成 {skipped}；源数据异常 {rejected}。")
    else:
        print(f"数据共 {seen} 行；跳过已完成 {skipped}；源数据异常 {rejected}；待标注 {len(tasks)}（已按长度降序排列）。")
    return tasks, skipped, rejected, signature, system_text


def export_panel_parquet(output_dir: Path, input_parquet: Path, signature: str) -> Path | None:
    """将当前签名下所有已完成 JSON 汇总为可直接用于量化回测的单张 Parquet 宽表。"""
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = []
    for json_path in output_dir.glob("P*.json"):
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("schema_version") != SCHEMA_VERSION or data.get("status") != "ok":
            continue
        src = data.get("_source") or {}
        run = data.get("_run") or {}
        if src.get("input_parquet") != str(input_parquet):
            continue
        # 仅合并同签名配置的结果，防止混入历史不同提示词产物
        expected_fp = digest({"source": src, "signature": signature})
        if run.get("fingerprint") != expected_fp:
            continue

        agg = data.get("summary_factors") or {}
        flat = {
            "doc_id": data.get("doc_id"),
            "parquet_row": src.get("parquet_row"),
            "stock_code": src.get("stock_code"),
            "Coname": src.get("Coname"),
            "Year": src.get("Year"),
            "report_period": src.get("report_period"),
            "report_type": src.get("report_type"),
            "material_type": src.get("material_type"),
            "output_mode": data.get("output_mode"),
            "disclosed_count": agg.get("disclosed_count"),
            "sum_discrete_score": agg.get("sum_discrete_score"),
            "mean_discrete_score": agg.get("mean_discrete_score"),
            "sum_prob_score": agg.get("sum_prob_score"),
            "mean_prob_score": agg.get("mean_prob_score"),
            "input_tokens": run.get("input_tokens"),
            "truncated": run.get("truncated"),
            "generation_seconds": run.get("generation_seconds"),
        }
        for item in data.get("items", []):
            idx = item["id"]
            probs = item.get("probs") or {}
            flat[f"q{idx}_code"] = item.get("code")
            flat[f"q{idx}_score"] = item.get("score")
            flat[f"q{idx}_prob_score"] = item.get("prob_score")
            flat[f"q{idx}_cond_score"] = item.get("cond_score")
            flat[f"q{idx}_p_pos"] = probs.get("P")
            flat[f"q{idx}_p_neu"] = probs.get("Z")
            flat[f"q{idx}_p_neg"] = probs.get("N")
            flat[f"q{idx}_p_unk"] = probs.get("U")
            flat[f"q{idx}_evidence"] = item.get("evidence")
        rows.append(flat)

    if not rows:
        return None
    rows.sort(key=lambda r: (r["parquet_row"] is None, r["parquet_row"]))
    panel_path = output_dir / f"面板汇总_{input_parquet.stem}.parquet"
    temp_path = panel_path.with_name(f"{panel_path.name}.{os.getpid()}.tmp")
    table = pa.Table.from_pylist(rows)
    pq.write_table(table, temp_path, compression="zstd")
    os.replace(temp_path, panel_path)
    return panel_path


def check_dependencies():
    packages = {}
    for name in ("torch", "transformers", "accelerate", "pyarrow", "tqdm", "jinja2"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    if not packages["torch"]:
        raise RuntimeError("未找到 Torch，请先激活已有的 CUDA 环境 qwen-ft 再运行本脚本。")
    missing = [name for name, installed in packages.items() if not installed]
    if missing:
        raise RuntimeError(
            "当前环境缺少依赖，请执行：python -m pip install "
            + " ".join("transformers==5.12.0" if n == "transformers" else n for n in missing)
        )
    if tuple(int(part) for part in packages["transformers"].split(".")[:2]) < (5, 3):
        raise RuntimeError(
            f"当前 Transformers {packages['transformers']} 版本过低，请升级：\n"
            'python -m pip install -U "transformers==5.12.0" -i https://pypi.tuna.tsinghua.edu.cn/simple'
        )
    return packages


def environment_info():
    global torch
    import torch
    from transformers.utils import is_flash_linear_attention_available

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA 不可用，请检查 CUDA 版 PyTorch 与显卡驱动。")
    if LOCAL_GPU_ID < 0 or LOCAL_GPU_ID >= torch.cuda.device_count():
        raise ValueError(f"本地可见 GPU 索引 {LOCAL_GPU_ID} 越界；当前可见数={torch.cuda.device_count()}")
    torch.cuda.set_device(LOCAL_GPU_ID)
    torch.set_num_threads(CPU_THREADS)
    if not torch.cuda.is_bf16_supported():
        raise RuntimeError("当前 GPU 不支持 BF16。")

    packages = {}
    for pkg in ("torch", "transformers", "accelerate", "fla-core", "triton-windows"):
        try:
            packages[pkg] = version(pkg)
        except PackageNotFoundError:
            packages[pkg] = None

    free, total = torch.cuda.mem_get_info(LOCAL_GPU_ID)
    info = {
        "python": sys.version,
        "python_executable": sys.executable,
        "packages": packages,
        "cuda_runtime": torch.version.cuda,
        "physical_gpu": PHYSICAL_GPU_ID,
        "local_gpu": LOCAL_GPU_ID,
        "cuda_visible_devices": os.environ.get("CUDA_VISIBLE_DEVICES"),
        "gpu_name": torch.cuda.get_device_name(LOCAL_GPU_ID),
        "free_gib": round(free / 1024**3, 3),
        "total_gib": round(total / 1024**3, 3),
        "fla_detected": bool(is_flash_linear_attention_available()),
        "dtype": "bfloat16",
        "enable_thinking": False,
        "attention": ATTN_NAME,
        "cpu_threads": torch.get_num_threads(),
    }
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if not info["fla_detected"]:
        print("提示：FLA 未启用，GatedDeltaNet 将回退至原生 PyTorch 路径，速度会慢于 Triton 融合内核。")
    return info


def kernel_info(model) -> dict:
    layers = [m for m in model.modules() if type(m).__name__ == "Qwen3_5GatedDeltaNet"]

    def origin(fn):
        return getattr(fn, "__module__", "unknown")

    return {
        "linear_attention_layers": len(layers),
        "prefill_fla_layers": sum(origin(getattr(l, "chunk_gated_delta_rule", None)).startswith("fla.") for l in layers),
        "decode_fla_layers": sum(origin(getattr(l, "recurrent_gated_delta_rule", None)).startswith("fla.") for l in layers),
        "conv_prefill_origins": sorted({origin(getattr(l, "causal_conv1d_fn", None)) for l in layers}),
        "conv_decode_origins": sorted({origin(getattr(l, "causal_conv1d_update", None)) for l in layers}),
    }


def chunked_sdpa(query, key, value, attention_mask, dropout, scaling, causal, chunk_size=QUERY_CHUNK_SIZE):
    """低显存因果分块注意力：利用下三角因果特性仅切片有效前序 Key（计算量减半），优先零拷贝 GQA。"""
    groups = query.shape[1] // key.shape[1]
    qlen, klen = query.shape[-2], key.shape[-2]
    offset = klen - qlen
    output = query.new_empty((*query.shape[:-1], value.shape[-1]))

    # 检测当前 PyTorch SDPA 是否支持在带掩码时使用 enable_gqa
    use_native_gqa = groups > 1
    expanded_k = expanded_v = None

    for start in range(0, qlen, chunk_size):
        end = min(start + chunk_size, qlen)
        q_chunk = query[..., start:end, :]

        if attention_mask is None and causal and offset >= 0:
            k_end = min(klen, offset + end)
            if start == 0 and offset == 0:
                sub_mask = None
                sub_causal = True
            else:
                k_pos = torch.arange(k_end, device=query.device)[None, :]
                q_pos = (offset + torch.arange(start, end, device=query.device))[:, None]
                sub_mask = k_pos <= q_pos
                sub_causal = False
        else:
            k_end = klen
            sub_causal = False
            if attention_mask is not None:
                sub_mask = attention_mask[..., :klen] if attention_mask.shape[-2] == 1 else attention_mask[..., start:end, :klen]
            elif causal:
                k_pos = torch.arange(klen, device=query.device)[None, :]
                q_pos = torch.arange(start, end, device=query.device)[:, None]
                sub_mask = k_pos <= q_pos
            else:
                sub_mask = None

        if groups > 1 and use_native_gqa:
            try:
                output[..., start:end, :] = torch.nn.functional.scaled_dot_product_attention(
                    q_chunk,
                    key[..., :k_end, :],
                    value[..., :k_end, :],
                    attn_mask=sub_mask,
                    dropout_p=dropout,
                    is_causal=sub_causal,
                    scale=scaling,
                    enable_gqa=True,
                )
                continue
            except (TypeError, RuntimeError):
                use_native_gqa = False

        if groups > 1:
            if expanded_k is None:
                expanded_k = key.repeat_interleave(groups, dim=1)
                expanded_v = value.repeat_interleave(groups, dim=1)
            k_slice, v_slice = expanded_k[..., :k_end, :], expanded_v[..., :k_end, :]
        else:
            k_slice, v_slice = key[..., :k_end, :], value[..., :k_end, :]

        output[..., start:end, :] = torch.nn.functional.scaled_dot_product_attention(
            q_chunk,
            k_slice,
            v_slice,
            attn_mask=sub_mask,
            dropout_p=dropout,
            is_causal=sub_causal,
            scale=scaling,
        )
    return output


def fused_sdpa(query, key, value, mask, dropout, scaling, causal):
    """RTX 4090 (SM89) 优先走零拷贝原生 GQA FlashAttention-2，节省约 400~800MB 峰值显存。"""
    from torch.nn.attention import SDPBackend, sdpa_kernel

    groups = query.shape[1] // key.shape[1]
    backends = [SDPBackend.FLASH_ATTENTION, SDPBackend.CUDNN_ATTENTION, SDPBackend.EFFICIENT_ATTENTION]

    if groups > 1 and mask is None:
        try:
            with warnings.catch_warnings(), sdpa_kernel(backends):
                warnings.simplefilter("ignore", UserWarning)
                return torch.nn.functional.scaled_dot_product_attention(
                    query,
                    key,
                    value,
                    attn_mask=None,
                    dropout_p=dropout,
                    scale=scaling,
                    is_causal=causal,
                    enable_gqa=True,
                )
        except (TypeError, RuntimeError):
            pass

    if groups > 1:
        key = key.repeat_interleave(groups, dim=1)
        value = value.repeat_interleave(groups, dim=1)
    with warnings.catch_warnings(), sdpa_kernel(backends):
        warnings.simplefilter("ignore", UserWarning)
        return torch.nn.functional.scaled_dot_product_attention(
            query, key, value, attn_mask=mask, dropout_p=dropout, scale=scaling, is_causal=causal
        )


def memory_safe_sdpa(module, query, key, value, attention_mask, dropout=0.0, scaling=None, is_causal=None, **kwargs):
    if query.shape[-2] == 1:
        from transformers.integrations.sdpa_attention import sdpa_attention_forward
        return sdpa_attention_forward(module, query, key, value, attention_mask, dropout, scaling, is_causal, **kwargs)

    causal = query.shape[-2] > 1 and attention_mask is None and (
        is_causal if is_causal is not None else getattr(module, "is_causal", True)
    )
    ATTENTION_STATS["max_prefill_query_tokens"] = max(
        ATTENTION_STATS.get("max_prefill_query_tokens", 0), query.shape[-2]
    )
    oom = False
    try:
        output = fused_sdpa(query, key, value, attention_mask, dropout, scaling, causal)
        ATTENTION_STATS["fused_prefill_calls"] = ATTENTION_STATS.get("fused_prefill_calls", 0) + 1
        return output.transpose(1, 2).contiguous(), None
    except RuntimeError as exc:
        reason = str(exc).lower()
        if any(w in reason for w in ("illegal memory access", "device-side assert")):
            raise
        if not any(
            w in reason
            for w in (
                "no available kernel",
                "no viable backend",
                "out of memory",
                "not supported",
                "requires",
                "not compiled",
                "execution plan",
                "cudnn_status",
            )
        ):
            raise
        ATTENTION_STATS["last_fused_failure"] = str(exc)[:600]
        oom = "out of memory" in reason

    if oom:
        torch.cuda.empty_cache()
    ATTENTION_STATS["chunked_prefill_calls"] = ATTENTION_STATS.get("chunked_prefill_calls", 0) + 1
    ATTENTION_STATS["query_chunk_size"] = QUERY_CHUNK_SIZE
    output = chunked_sdpa(query, key, value, attention_mask, dropout, scaling, causal)
    return output.transpose(1, 2).contiguous(), None


def memory_info() -> dict:
    try:
        free, total = torch.cuda.mem_get_info(LOCAL_GPU_ID)
        return {
            "free_gib": round(free / 1024**3, 3),
            "total_gib": round(total / 1024**3, 3),
            "allocated_gib": round(torch.cuda.memory_allocated(LOCAL_GPU_ID) / 1024**3, 3),
            "reserved_gib": round(torch.cuda.memory_reserved(LOCAL_GPU_ID) / 1024**3, 3),
        }
    except Exception:
        return {}


def load_model():
    from transformers import AutoConfig, AutoTokenizer, Qwen3_5ForCausalLM
    from transformers.modeling_utils import AttentionInterface

    AttentionInterface.register("sdpa", memory_safe_sdpa)
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True
    torch.set_float32_matmul_precision("high")

    config = AutoConfig.from_pretrained(MODEL_PATH, local_files_only=True)
    if config.model_type not in ("qwen3_5", "qwen3_5_text"):
        raise ValueError(f"需要 Qwen3.5 密集模型，当前 model_type={config.model_type}")
    text_config = config.get_text_config()
    if MODEL_CONTEXT_LIMIT > text_config.max_position_embeddings:
        raise ValueError("上下文上限超过模型 max_position_embeddings")

    tokenizer = AutoTokenizer.from_pretrained(MODEL_PATH, local_files_only=True)
    print(f"正在把 Qwen3.5-9B 纯文本主干以 BF16 加载到物理 GPU {PHYSICAL_GPU_ID} (cuda:{LOCAL_GPU_ID})…", flush=True)
    model, loading = Qwen3_5ForCausalLM.from_pretrained(
        MODEL_PATH,
        config=text_config,
        dtype=torch.bfloat16,
        device_map={"": LOCAL_GPU_ID},
        attn_implementation=ATTN_NAME,
        local_files_only=True,
        output_loading_info=True,
    )
    if loading.get("missing_keys") or loading.get("mismatched_keys"):
        raise RuntimeError(f"文本权重加载不完整，停止运行：{loading}")

    model.eval().requires_grad_(False)
    if any(p.device.type != "cuda" or p.device.index != LOCAL_GPU_ID for p in model.parameters()):
        raise RuntimeError("发现不在指定 GPU 上的参数，禁止 CPU/磁盘卸载")
    if model.get_input_embeddings().weight.dtype != torch.bfloat16:
        raise RuntimeError("主权重未按 BF16 加载")

    model.generation_config.cache_implementation = None
    model.generation_config.do_sample = False
    model.generation_config.temperature = None
    model.generation_config.top_p = None
    model.generation_config.top_k = None

    fsm = build_fsm_resources(
        tokenizer,
        vocab_size=text_config.vocab_size,
        eos_ids=model.generation_config.eos_token_id,
        device=f"cuda:{LOCAL_GPU_ID}",
    )

    status = kernel_info(model)
    status["full_attention_policy"] = f"native_gqa_flash_first_then_triangular_chunks_{QUERY_CHUNK_SIZE}"
    print("实际内核路径：", json.dumps(status, ensure_ascii=False), flush=True)
    torch.cuda.synchronize(LOCAL_GPU_ID)
    return model, tokenizer, fsm, status


def encode_messages(messages, tokenizer):
    return tokenizer.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        enable_thinking=False,
        return_tensors="pt",
        return_dict=False,
    )


def prepare_input(messages, tokenizer, max_tokens: int):
    ids = encode_messages(messages, tokenizer)
    length = ids.shape[1]
    if length <= max_tokens:
        return ids, length, False
    if not ALLOW_TRUNCATION:
        raise ValueError(f"输入 {length} tokens 超过上限 {max_tokens}（未开启截断；如需首尾保留截断可加 --allow-truncate）")

    # 首尾保留截断：保留系统提示词+开头60%正文+结尾40%正文（兼顾主营概况与文末未来展望）
    sys_ids = encode_messages([messages[0], {"role": "user", "content": ""}], tokenizer)
    overhead = min(sys_ids.shape[1] + 32, max_tokens // 4)
    body_budget = max_tokens - overhead
    head_len = overhead + int(body_budget * 0.6)
    tail_len = max_tokens - head_len
    truncated_ids = torch.cat([ids[:, :head_len], ids[:, -tail_len:]], dim=1)
    return truncated_ids, length, True


def generate_answer(model, tokenizer, input_ids, max_new_tokens: int, logits_processor=None):
    ATTENTION_STATS.clear()
    device = f"cuda:{LOCAL_GPU_ID}"
    input_ids = input_ids.to(device, non_blocking=True)
    input_len = input_ids.shape[1]
    start_event = torch.cuda.Event(enable_timing=True)
    prefill_event = torch.cuda.Event(enable_timing=True)
    end_event = torch.cuda.Event(enable_timing=True)
    prefill_recorded = False

    def first_forward_finished(module, args, output):
        nonlocal prefill_recorded
        if not prefill_recorded:
            prefill_event.record()
            prefill_recorded = True

    handle = model.register_forward_hook(first_forward_finished)
    try:
        torch.cuda.synchronize(LOCAL_GPU_ID)
        start = time.perf_counter()
        start_event.record()
        with torch.inference_mode():
            output = model.generate(
                input_ids=input_ids,
                attention_mask=torch.ones_like(input_ids),
                max_new_tokens=max_new_tokens,
                do_sample=False,
                num_beams=1,
                use_cache=True,
                logits_to_keep=1,
                return_dict_in_generate=False,
                output_scores=False,
                logits_processor=logits_processor,
                pad_token_id=tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id,
            )
        end_event.record()
        torch.cuda.synchronize(LOCAL_GPU_ID)
        elapsed = time.perf_counter() - start
        new_ids = output[0, input_len:].detach().cpu().clone()
        count = new_ids.numel()
        metrics = {
            "generation_seconds": round(elapsed, 6),
            "generation_tokens_per_second": round(count / elapsed, 3) if elapsed else 0,
            "output_tokens": count,
            "attention_runtime": dict(ATTENTION_STATS),
        }
        if prefill_recorded:
            prefill = start_event.elapsed_time(prefill_event) / 1000
            decode = prefill_event.elapsed_time(end_event) / 1000
            metrics.update(
                prefill_seconds=round(prefill, 6),
                decode_seconds=round(decode, 6),
                decode_tokens_per_second=round(max(count - 1, 0) / decode, 3) if decode > 0 else 0,
            )
        return new_ids, metrics
    finally:
        handle.remove()


def warmup(model, tokenizer, fsm: dict, system_text: str, mode: str) -> float:
    print("正在预热受限状态机与 Triton 内核（不保存结果）…", flush=True)
    dummy_msgs = [
        {"role": "system", "content": system_text},
        {"role": "user", "content": "【材料类型】定期报告·管理层讨论与分析（年报）\n【正文内容】\n报告期内公司主力产品销量同比增长12%，期末在手订单充裕，预计明年业务平稳增长。"},
    ]
    ids = encode_messages(dummy_msgs, tokenizer)
    proc, proc_list = make_logits_processor(fsm, ids.shape[1], mode)
    start = time.perf_counter()
    new_ids, _ = generate_answer(model, tokenizer, ids, max_new_tokens_for_mode(mode), logits_processor=proc_list)
    if len(proc.item_probs) != ITEM_COUNT:
        raise RuntimeError(f"预热状态机校验未通过：仅捕获 {len(proc.item_probs)} 项概率")
    seconds = time.perf_counter() - start
    print(f"预热完成：{seconds:.1f}秒（生成 {new_ids.numel()} tokens）。", flush=True)
    return seconds


def output_hit_limit(new_ids, max_new: int, eos_set: set[int]) -> bool:
    return new_ids.numel() >= max_new and (not new_ids.numel() or int(new_ids[-1].item()) not in eos_set)


def process_one(task: dict, model, tokenizer, fsm: dict, output_dir: Path, mode: str) -> dict:
    ATTENTION_STATS.clear()
    start = time.perf_counter()
    max_new = max_new_tokens_for_mode(mode)
    result = {"doc_id": task["task_id"], "gpu": PHYSICAL_GPU_ID, "source": task["source"], "success": False}
    try:
        result["memory_before"] = memory_info()
        input_budget = min(MAX_INPUT_TOKENS, MODEL_CONTEXT_LIMIT - max_new)
        input_ids, original_len, truncated = prepare_input(task["messages"], tokenizer, input_budget)
        result.update(input_tokens=original_len, effective_input_tokens=int(input_ids.shape[1]), truncated=truncated)

        torch.cuda.reset_peak_memory_stats(LOCAL_GPU_ID)
        proc, proc_list = make_logits_processor(fsm, input_ids.shape[1], mode)
        new_ids, metrics = generate_answer(model, tokenizer, input_ids, max_new, logits_processor=proc_list)
        result.update(metrics)

        answer = tokenizer.decode(new_ids, skip_special_tokens=True).strip()
        output_path = output_dir / f"{task['task_id']}.json"
        if output_hit_limit(new_ids, max_new, fsm["eos_set"]):
            atomic_text(output_path.with_suffix(".raw.txt"), answer)
            raise ValueError("输出达到 Token 上限且未正常结束，已保存 .raw.txt")

        data = parse_answer(answer, task, proc.item_probs, mode)
        result["codes"] = [item["code"] for item in data["items"]]
        result["scores"] = [item["score"] for item in data["items"]]
        result["prob_scores"] = [item["prob_score"] for item in data["items"]]
        result["disclosed_count"] = data["summary_factors"]["disclosed_count"]

        data["_source"] = task["source"]
        data["_run"] = {
            "fingerprint": task["fingerprint"],
            "model_path": str(MODEL_PATH),
            "gpu": PHYSICAL_GPU_ID,
            "dtype": "bfloat16",
            "enable_thinking": False,
            "attention": ATTN_NAME,
            "input_tokens": original_len,
            "effective_input_tokens": int(input_ids.shape[1]),
            "truncated": truncated,
            **metrics,
            "finished_at": datetime.now().isoformat(timespec="seconds"),
            "output_mode": mode,
            "evidence_generated": mode == "evidence",
        }
        atomic_text(output_path, json.dumps(data, ensure_ascii=False, indent=2, default=str))
        if SAVE_MARKDOWN:
            atomic_text(output_path.with_suffix(".md"), render_report(data))
        result["success"] = True
    except Exception as exc:
        result.update(error_type=type(exc).__name__, error=str(exc), traceback=traceback.format_exc())
    finally:
        result["memory_after"] = memory_info()
        result.setdefault("attention_runtime", dict(ATTENTION_STATS))
        result["seconds"] = round(time.perf_counter() - start, 6)
        try:
            result["peak_allocated_gib"] = round(torch.cuda.max_memory_allocated(LOCAL_GPU_ID) / 1024**3, 3)
            result["peak_reserved_gib"] = round(torch.cuda.max_memory_reserved(LOCAL_GPU_ID) / 1024**3, 3)
        except Exception:
            pass
    return result


def resolve_worker_visible_device(physical_gpu: int, parent_cvd: str | None) -> str:
    if not parent_cvd:
        return str(physical_gpu)
    parts = [p.strip() for p in parent_cvd.split(",") if p.strip()]
    if 0 <= physical_gpu < len(parts):
        return parts[physical_gpu]
    return str(physical_gpu)


def worker(
    physical_gpu: int,
    config: dict,
    task_queue,
    events,
    stop,
    output_dir: Path,
    worker_log: Path,
):
    global PHYSICAL_GPU_ID, LOCAL_GPU_ID, MODEL_PATH, CPU_THREADS, MAX_INPUT_TOKENS, ALLOW_TRUNCATION, SAVE_MARKDOWN

    # 必须在导入 torch / triton 之前完成单卡隔离与独立 Triton 缓存绑定（避免 Windows 双进程文件锁冲突与副卡占用 GPU0 显存）
    os.environ["CUDA_VISIBLE_DEVICES"] = resolve_worker_visible_device(physical_gpu, config.get("parent_cvd"))
    triton_cache = output_dir / f".triton_cache_gpu{physical_gpu}"
    triton_cache.mkdir(parents=True, exist_ok=True)
    os.environ["TRITON_CACHE_DIR"] = str(triton_cache)
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "garbage_collection_threshold:0.8,max_split_size_mb:512")

    PHYSICAL_GPU_ID = physical_gpu
    LOCAL_GPU_ID = 0
    MODEL_PATH = Path(config["model_path"])
    CPU_THREADS = config["cpu_threads"]
    MAX_INPUT_TOKENS = config["max_input_tokens"]
    ALLOW_TRUNCATION = config["allow_truncation"]
    SAVE_MARKDOWN = config["save_markdown"]
    mode = config["output_mode"]
    system_text = config["system_text"]

    with worker_log.open("w", encoding="utf-8", buffering=1) as log:
        with redirect_stdout(log), redirect_stderr(log):
            try:
                info = environment_info()
                events.put({"kind": "stage", "gpu": physical_gpu, "stage": "加载模型"})
                model, tokenizer, fsm, kernels = load_model()
                events.put({"kind": "stage", "gpu": physical_gpu, "stage": "预热"})
                warmup_seconds = warmup(model, tokenizer, fsm, system_text, mode)
                info.update(
                    kernels=kernels,
                    warmup_seconds=round(warmup_seconds, 3),
                    model_path=str(MODEL_PATH),
                    pid=os.getpid(),
                )
                atomic_text(worker_log.with_suffix(".json"), json.dumps(info, ensure_ascii=False, indent=2))
                events.put({"kind": "ready", "gpu": physical_gpu, "info": info})

                while not stop.is_set():
                    try:
                        task = task_queue.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if task is None:
                        break
                    result = process_one(task, model, tokenizer, fsm, output_dir, mode)
                    fatal = (
                        STOP_ON_ERROR
                        and not result["success"]
                        and result.get("error_type") in ("RuntimeError", "OutOfMemoryError", "AcceleratorError")
                    )
                    events.put({"kind": "result", "gpu": physical_gpu, "result": result, "fatal": fatal})
                    if fatal:
                        return
            except Exception:
                error = traceback.format_exc()
                print(error, flush=True)
                events.put({"kind": "fatal", "gpu": physical_gpu, "error": error})


def run_workers(tasks: list[dict], output_dir: Path, run_id: str, system_text: str, mode: str) -> dict:
    from tqdm import tqdm

    context = mp.get_context("spawn")
    events = context.Queue()
    task_queue = context.Queue()
    stop = context.Event()
    processes = {}
    config = {
        "model_path": str(MODEL_PATH),
        "cpu_threads": CPU_THREADS,
        "max_input_tokens": MAX_INPUT_TOKENS,
        "allow_truncation": ALLOW_TRUNCATION,
        "save_markdown": SAVE_MARKDOWN,
        "output_mode": mode,
        "system_text": system_text,
        "parent_cvd": os.environ.get("CUDA_VISIBLE_DEVICES"),
    }
    start = time.perf_counter()
    summary = {
        "success": 0,
        "failed": 0,
        "unprocessed": len(tasks),
        "output_tokens": 0,
        "summed_gpu_generation_seconds": 0.0,
        "stopped_on_runtime_error": False,
        "gpu_results": {str(gpu): {"success": 0, "failed": 0} for gpu in GPU_IDS},
    }
    log_path = output_dir / f"运行记录_{run_id}.jsonl"
    startup_info = {}

    def receive():
        while True:
            try:
                event = events.get(timeout=1.0)
            except queue.Empty:
                for gpu, proc in processes.items():
                    if not proc.is_alive():
                        raise RuntimeError(
                            f"GPU {gpu} 进程异常退出（exitcode={proc.exitcode}）；请查看 GPU{gpu}_{run_id}.log"
                        )
                continue
            if event["kind"] == "fatal":
                raise RuntimeError(f"GPU {event['gpu']} 初始化或运行致命错误：\n{event['error']}")
            return event

    try:
        for gpu in GPU_IDS:
            proc = context.Process(
                target=worker,
                args=(gpu, config, task_queue, events, stop, output_dir, output_dir / f"GPU{gpu}_{run_id}.log"),
                name=f"Qwen35_GPU{gpu}",
            )
            proc.start()
            processes[gpu] = proc

        with tqdm(total=len(GPU_IDS), desc="双卡4090隔离加载与预热", unit="卡", dynamic_ncols=True) as bar:
            stages = {gpu: "启动中" for gpu in GPU_IDS}
            while len(startup_info) < len(GPU_IDS):
                event = receive()
                gpu = event["gpu"]
                if event["kind"] == "stage":
                    stages[gpu] = event["stage"]
                elif event["kind"] == "ready" and gpu not in startup_info:
                    startup_info[gpu] = event["info"]
                    stages[gpu] = "就绪"
                    bar.update(1)
                else:
                    raise RuntimeError(f"未知启动事件：{event}")
                bar.set_postfix_str(" ".join(f"GPU{g}:{stages[g]}" for g in GPU_IDS), refresh=True)

        summary["startup_seconds"] = round(time.perf_counter() - start, 3)
        summary["gpu_startup"] = startup_info
        print("双卡已就绪，开始按长度降序流式预取推理…", flush=True)

        pending = iter(tasks)
        in_flight_ids = set()
        sentinels_sent = False
        prefetch_target = len(GPU_IDS) * 2  # 每卡预缓冲2篇，消除主进程写盘与IPC往返空转

        def top_up_queue():
            nonlocal sentinels_sent
            while len(in_flight_ids) < prefetch_target:
                nxt = next(pending, None)
                if nxt is None:
                    if not sentinels_sent:
                        for _ in GPU_IDS:
                            task_queue.put(None)
                        sentinels_sent = True
                    break
                in_flight_ids.add(nxt["task_id"])
                task_queue.put(nxt)

        top_up_queue()
        labeling_start = time.perf_counter()

        with log_path.open("w", encoding="utf-8") as log, tqdm(
            total=len(tasks),
            desc=f"双卡10项评估({mode})",
            unit="篇",
            smoothing=0.05,
            dynamic_ncols=True,
            bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}, {rate_fmt}{postfix}]",
        ) as bar:
            while bar.n < len(tasks):
                event = receive()
                if event["kind"] != "result":
                    raise RuntimeError(f"运行期收到异常事件：{event}")
                gpu = event["gpu"]
                result = event["result"]
                doc_id = result.get("doc_id")
                if doc_id not in in_flight_ids:
                    raise RuntimeError(f"收到未登记的任务结果：{doc_id}")
                in_flight_ids.remove(doc_id)

                log.write(json.dumps(result, ensure_ascii=False, default=str) + "\n")
                log.flush()

                status = "success" if result["success"] else "failed"
                summary[status] += 1
                summary["gpu_results"][str(gpu)][status] += 1
                summary["output_tokens"] += result.get("output_tokens", 0)
                summary["summed_gpu_generation_seconds"] += result.get("generation_seconds", 0)
                summary["unprocessed"] -= 1
                bar.update(1)

                elapsed = time.perf_counter() - labeling_start
                remaining = elapsed / bar.n * (len(tasks) - bar.n)
                finish = datetime.now() + timedelta(seconds=remaining)
                bar.set_postfix_str(
                    f"成功={summary['success']} 失败={summary['failed']} "
                    f"GPU{gpu}={result.get('generation_seconds', 0):.2f}s({result.get('input_tokens', 0)}tok) "
                    f"ETA={finish:%H:%M:%S}",
                    refresh=True,
                )
                if not result["success"]:
                    tqdm.write(f"GPU {gpu} | {doc_id} 失败：{result.get('error')}")
                if event.get("fatal"):
                    summary["stopped_on_runtime_error"] = True
                    break
                top_up_queue()

        summary["labeling_seconds"] = round(time.perf_counter() - labeling_start, 3)
        summary["total_seconds"] = round(time.perf_counter() - start, 3)
        elapsed = max(summary["labeling_seconds"], 1e-6)
        summary["successful_documents_per_hour"] = round(summary["success"] / elapsed * 3600, 3)
        summary["aggregate_output_tokens_per_second"] = round(summary["output_tokens"] / elapsed, 3)
        summary["log_path"] = str(log_path)
        return summary
    except BaseException:
        atomic_text(
            output_dir / f"异常退出_{run_id}.json",
            json.dumps({**summary, "error": traceback.format_exc()}, ensure_ascii=False, indent=2),
        )
        raise
    finally:
        stop.set()
        for proc in processes.values():
            proc.join(timeout=5)
        for proc in processes.values():
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=5)
        for ch in (events, task_queue):
            ch.cancel_join_thread()
            ch.close()


def main():
    global MODEL_PATH, INPUT_PARQUET, OUTPUT_DIR, PROMPT_FILE, DEFAULT_MATERIAL_TYPE
    global PHYSICAL_GPU_ID, LOCAL_GPU_ID, GPU_IDS, CPU_THREADS
    global OUTPUT_MODE, MAX_INPUT_TOKENS, ALLOW_TRUNCATION, SAVE_MARKDOWN

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=0, help="本次最多处理的未完成篇数；0=全部，试跑建议4")
    parser.add_argument("--model", type=Path, default=MODEL_PATH, help="本地 Qwen3.5-9B 模型目录")
    parser.add_argument("--input", type=Path, default=INPUT_PARQUET, help="输入 Parquet 路径")
    parser.add_argument("--output", type=Path, default=None, help="输出目录（默认随输入文件名自动命名）")
    parser.add_argument("--gpus", type=int, nargs="+", default=list(GPU_IDS), help="使用的GPU编号列表，默认 0 1")
    parser.add_argument("--cpu-threads", type=int, default=CPU_THREADS, help="每个GPU进程的CPU线程数")
    parser.add_argument("--prompt", type=Path, help="可选外部提示词文件路径")
    parser.add_argument("--material-type", choices=("mda", "qa", "combined"), default=DEFAULT_MATERIAL_TYPE)
    parser.add_argument(
        "--mode",
        choices=("evidence", "scores_only"),
        default=OUTPUT_MODE,
        help="evidence=15字微证据+评级+连续概率（默认推荐）；scores_only=仅评级+连续概率（极速）",
    )
    parser.add_argument("--max-input-tokens", type=int, default=MAX_INPUT_TOKENS, help="单篇最大输入Token上限，默认30000")
    parser.add_argument("--allow-truncate", action="store_true", help="超长文档允许按首60%%+尾40%%保留截断（默认关闭）")
    parser.add_argument("--save-md", action="store_true", help="额外为每篇生成 .md 预览表（默认关闭以减少NTFS小文件）")
    parser.add_argument("--check-env", action="store_true", help="仅检查GPU环境与依赖，不加载模型")

    args = parser.parse_args()
    if args.limit < 0 or args.cpu_threads < 1 or args.max_input_tokens < 1024:
        parser.error("--limit 须非负，--cpu-threads 须为正数，--max-input-tokens 须 >= 1024")
    if min(args.gpus) < 0 or len(set(args.gpus)) != len(args.gpus):
        parser.error("--gpus 必须指定互不重复的非负 GPU 编号")

    GPU_IDS = tuple(args.gpus)
    CPU_THREADS = args.cpu_threads
    MODEL_PATH = args.model
    INPUT_PARQUET = args.input
    DEFAULT_MATERIAL_TYPE = args.material_type
    OUTPUT_MODE = args.mode
    MAX_INPUT_TOKENS = args.max_input_tokens
    ALLOW_TRUNCATION = args.allow_truncate
    SAVE_MARKDOWN = args.save_md

    if args.output is not None:
        OUTPUT_DIR = args.output
    else:
        suffix = "微证据概率" if OUTPUT_MODE == "evidence" else "纯评分概率"
        OUTPUT_DIR = ROOT / f"模型结果_Qwen35_9B_10项_{suffix}_{INPUT_PARQUET.stem}"

    if args.prompt:
        PROMPT_FILE = args.prompt
        if not PROMPT_FILE.is_file():
            parser.error(f"提示词文件不存在：{PROMPT_FILE}")

    check_dependencies()
    if args.check_env:
        for gpu in GPU_IDS:
            PHYSICAL_GPU_ID = gpu
            LOCAL_GPU_ID = gpu
            environment_info()
        return 0

    if not MODEL_PATH.is_dir():
        raise FileNotFoundError(f"模型目录不存在：{MODEL_PATH}")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + f"_{os.getpid()}"
    tasks, skipped, rejected, signature, system_text = load_tasks(
        args.limit, OUTPUT_DIR / f"源数据异常_{run_id}.jsonl", OUTPUT_MODE
    )
    atomic_text(OUTPUT_DIR / f"本次提示词_{run_id}.txt", system_text)

    if not tasks:
        panel_path = export_panel_parquet(OUTPUT_DIR, INPUT_PARQUET, signature)
        print(f"无新增待处理任务；已完成={skipped}，源数据异常={rejected}")
        if panel_path:
            print(f"已刷新汇总面板：{panel_path}")
        return 1 if rejected else 0

    print("输入文件：", INPUT_PARQUET)
    print("输出目录：", OUTPUT_DIR)
    print(f"运行模式：{OUTPUT_MODE} | GPU：{GPU_IDS} | 单篇输入上限：{MAX_INPUT_TOKENS} tokens")
    summary = run_workers(tasks, OUTPUT_DIR, run_id, system_text, OUTPUT_MODE)
    panel_path = export_panel_parquet(OUTPUT_DIR, INPUT_PARQUET, signature)
    summary.update(
        skipped=skipped,
        source_rejected=rejected,
        item_count=ITEM_COUNT,
        output_mode=OUTPUT_MODE,
        schema_version=SCHEMA_VERSION,
        panel_parquet=str(panel_path) if panel_path else None,
    )
    atomic_text(OUTPUT_DIR / f"运行汇总_{run_id}.json", json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if panel_path:
        print(f"已生成可直接回测的量化因子面板：{panel_path}")
    return 1 if summary["failed"] or rejected or summary["unprocessed"] else 0


if __name__ == "__main__":
    mp.freeze_support()
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已中断；已完成的单篇 JSON 已落盘，重跑时会自动校验并跳过。")
        raise SystemExit(130)
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)