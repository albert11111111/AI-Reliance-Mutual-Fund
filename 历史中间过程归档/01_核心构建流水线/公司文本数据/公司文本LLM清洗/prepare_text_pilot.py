"""14题文本清洗试点：固定抽样50篇，保留原文和备用块，不调用外部模型。

直接运行生成全套试点；--sample-only 只抽样检查。每次另建结果目录。
字符位置为 Python 字符索引，左闭右开，相对于 parquet 中的原始 text。
"""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re

import pandas as pd

BASE = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
SOURCE = BASE / "公司文本数据/公司半年度文本整理/结果/20261111_221129"
KEYS = ["stock_code", "report_period"]
SEED = 20261115
SHORT_CHARS = 12000
MAX_BLOCK = 1200
PACKET_CHARS = 16000  # 字符预算，不冒充任何模型的 token 上限

# 这些词用于高召回候选筛选，不直接判断情绪、主体或预期方向。
TOPICS = {
    "Q01": r"宏观|中国经济|国内经济|我国经济|国民经济|经济增长|经济复苏|经济回升|经济形势|GDP|内需|财政政策|货币政策",
    "Q02": r"全球|世界经济|国际经济|海外经济|欧美|美国经济|欧洲经济|地缘|国际贸易|贸易摩擦|关税",
    "Q03": r"行业|产业|景气|竞争|供需|供给侧",
    "Q04": r"盈利|经营前景|经营状况|经营形势|业绩|财务状况|现金流|持续经营|经营压力|经营目标",
    "Q05": r"利润|盈利|亏损|扭亏|增利|毛利|净利",
    "Q06": r"营业收入|营收|销售收入|主营业务收入|营业额|销售额|收入增长|收入下降",
    "Q07": r"资本性?支出|资本开支|固定资产投资|项目投资|非股权投资|投资计划|购建|扩建|新建|技改|设备购|厂房|在建工程|募投|募集资金|超募资金|扩产|产能",
    "Q08": r"薪酬|薪资|工资|薪金|人工成本|职工费用|员工费用|人力成本|用工成本|劳动力成本",
    "Q09": r"员工|职工|招聘|裁员|用工|人数|人员规模|人员数量|减员|扩招",
    "Q10": r"需求|订单|订货|客户采购|市场容量|市场空间|市场前景|消费意愿",
    "Q11": r"产量|生产数量|生产计划|增产|减产|停产|复产|排产|开工率|产能利用|产销",
    "Q12": r"售价|销售价格|产品价格|服务价格|提价|降价|涨价|定价|收费标准|价格竞争",
    "Q13": r"原材料|原料|投入品|采购价格|采购成本|大宗商品|能源价格|油价|煤价|钢价|电价|燃料",
    "Q14": r"资本成本|融资成本|筹资成本|资金成本|借款利率|贷款利率|融资利率|最低.*?回报|回报.*?门槛|要求收益率|内部收益率|折现率|贴现率|WACC|资本回报要求",
}
TOPICS = {key: re.compile(value, re.I) for key, value in TOPICS.items()}
FORWARD = re.compile(r"预计|预期|展望|前景|未来|明年|下半年|下一年度|下一报告期|下一步|新的一年|计划|拟|将|有望|力争|回暖|向好")
RISK = re.compile(r"风险|压力|不确定|挑战|困难|恶化|疲软|下行|下滑|萎缩|短缺")
PRIORITY = re.compile(r"展望|行业.{0,6}(趋势|前景)|经营计划|发展战略|未来发展|未来.{0,8}规划|风险")
# 标题必须有明确编号；无编号的展望标题另捕获。不能把3.14这类小数切开。
TITLE = re.compile(
    r"(?:[一二三四五六七八九十]+、|[（(][一二三四五六七八九十\d]+[）)])"
    r"(?:公司关于公司未来发展的讨论与分析|对公司未来发展的展望|公司未来发展的展望|公司未来发展规划)"
    r"|(?:第[一二三四五六七八九十\d]+[章节]|[一二三四五六七八九十]+、|"
    r"[（(][一二三四五六七八九十\d]+[）)]|\d+、|\d+(?:\.\d+){1,3})"
    r"[ \t]*[\u4e00-\u9fffA-Za-z][^。！？；，：“”\"《》\n\d]{1,35}?(?="
    r"(?:20\d{2}年|\d+\.\d|报告期|本公司|公司|本行|本集团|√|□|[。；\n（(]|$))"
    r"|(?:对公司未来发展的展望|未来展望|宏观及行业环境展望|经营计划)(?=20\d{2}年|报告期|本公司|公司|本行)"
)
TITLE_WORDS = re.compile(r"情况|分析|计划|战略|展望|风险|业务|管理|经营|行业|趋势|投资|财务|产销|收入|支出|成本|市场|发展|事项")
BOILERPLATE = re.compile(r"获评|荣获|奖项|联系电话|传真|注册地址|董事会秘书|内部审计制度|公司治理结构")
HISTORICAL = re.compile(r"报告期内|上年同期|去年|本期金额|上期金额|年初余额|年末余额|同比")
TIME = re.compile(r"20\d{2}年(?:上半年|下半年|全年|[一二三四1-4]季度)?|上半年|下半年|明年|未来|长期|下一年度")


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sample_index():
    """42个年份×报告类型×长度分层名额，加8个明确行业案例；固定随机种子。"""
    index = pd.read_csv(SOURCE / "text_index.csv", dtype={"stock_code": str, "report_period": str})
    eligible = index.loc[
        index["text_present"].eq(True) & index["source_match"].eq("both")
        & index["decode_error"].eq(False) & index["valid_halfyear"].eq(True)
    ].copy()
    anchors = {
        "000001": "银行", "600036": "银行", "000333": "家电制造", "600031": "工程机械",
        "600019": "钢铁", "601088": "煤炭", "600519": "食品饮料", "600900": "电力",
    }
    fixed = eligible.loc[eligible["stock_code"].isin(anchors) & eligible["report_period"].eq("2024-12-31")].copy()
    if len(fixed) != 8:
        raise ValueError("指定行业案例未齐全，请核对索引，不自动替换")
    fixed["sample_reason"] = fixed["stock_code"].map(anchors).radd("行业案例：")
    fixed["sample_industry"] = fixed["stock_code"].map(anchors)
    pool = eligible.loc[~eligible.index.isin(fixed.index)].copy()
    parts = [fixed]
    for year in (2001, 2006, 2010, 2015, 2020, 2024, 2025):
        for month in ("06-30", "12-31"):
            group = pool.loc[pool["report_period"].eq(f"{year}-{month}")].sort_values(
                ["text_chars", "stock_code"])
            if len(group) < 3:
                raise ValueError(f"{year}-{month} 不足3篇")
            # 按排名切三组，即使相同长度很多也能稳定分层。
            bands = (pd.Series(range(len(group)), index=group.index) * 3 // len(group)).clip(upper=2)
            for band, label in enumerate(("短", "中", "长")):
                row = group.loc[bands.eq(band)].sample(n=1, random_state=SEED + year + band).copy()
                row["sample_reason"] = f"{year}-{month}：{label}文本"
                row["sample_industry"] = "未标注（不推断历史行业）"
                parts.append(row)
    return pd.concat(parts).sort_values(KEYS).reset_index(drop=True)


def load_documents(sample):
    """仅加载涉及年份，每次一个 parquet；核对选中公司和报告期，不按报告期做PIT推断。"""
    docs = []
    for relative, selection in sample.groupby("parquet_path"):
        data = pd.read_parquet(SOURCE / relative)
        found = selection[KEYS + ["sample_reason", "sample_industry"]].merge(
            data, on=KEYS, how="left", validate="1:1")
        if found["text"].isna().any():
            raise ValueError(f"{relative} 的抽样文本缺失")
        docs.extend(found.to_dict("records"))
    return sorted(docs, key=lambda row: (row["stock_code"], row["report_period"]))


def noise_spans(text):
    """仅自动去掉确定版式噪声；每次删除保留原文位置和原因。"""
    spans = []
    # 已观察到的“页码+公司名+章节名+报告年份”串。至少重复两次才认定页眉。
    header = re.compile(
        r"(?P<page>\d{1,3})(?P<body>[\u4e00-\u9fffA-Za-z（）()·]{2,40}股份有限公司"
        r"第[一二三四五六七八九十\d]+章管理层讨论与分析20\d{2}年(?:年度|半年度)报告)"
    )
    matches = list(header.finditer(text))
    counts = Counter(match["body"] for match in matches)
    for match in matches:
        if counts[match["body"]] >= 2:
            # 仅在明确句末/行首删除页码；与正文数值粘连时宁可残留页码。
            boundary = match.start() == 0 or text[match.start()-1] in "。！？；\n\r"
            start = match.start() if boundary else match.start("body")
            spans.append((start, match.end(), "重复页眉"))
    for match in re.finditer(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufeff\u200b]+", text):
        if not any(start <= match.start() < end for start, end, _ in spans):
            spans.append((match.start(), match.end(), "控制或零宽字符"))
    return sorted(spans)


def clean_span(text, start, end, noise):
    """按已记录的噪声位置重建文字；不变更数值、否定或标点。"""
    chunks, cursor = [], start
    for left, right, _ in noise:
        if right <= start or left >= end:
            continue
        chunks.append(text[cursor:max(cursor, left)])
        cursor = min(end, right)
    chunks.append(text[cursor:end])
    return re.sub(r"\s+", " ", "".join(chunks)).strip()


def find_titles(text, noise):
    """标题只作启发式辅助；排除金额、百分点和引述章节，宁可少识别。"""
    titles = {}
    for match in TITLE.finditer(text):
        title = match.group()
        if any(a <= match.start() < b for a, b, _ in noise):
            continue
        if match.start() and text[match.start()-1] in "“\"《":
            continue
        if not TITLE_WORDS.search(title) or title.startswith("0、"):
            continue
        if title[0].isdigit() and match.start() and text[match.start()-1] in "0123456789.,，":
            continue
        number = re.match(r"\d+(?:\.\d+)+", title)
        if number:
            # ponytail: 只识别1—30的小节编号；更大的编号保留原文但不认标题，后续可用版面解析替代。
            if any(not 1 <= int(part) <= 30 for part in number.group().split(".")):
                continue
            suffix = title[number.end():].lstrip()
            if suffix.startswith(("亿", "万", "元", "个百分点", "倍", "吨", "人", "年", "月")):
                continue
            level = number.group().count(".") + 1
        elif title.startswith(("（", "(")):
            level = 3
        elif re.match(r"[1-9]\d*、", title):
            level = 4
        else:
            level = 1
        titles[match.start()] = (title, level)
    return titles


def make_blocks(text):
    """先按标题、句末、换行分块；超长粘连表格按逗号或字符预算分割并标记。"""
    noise = noise_spans(text)
    titles = find_titles(text, noise)
    cuts = {0, len(text), *titles.keys()}
    cuts.update(match.end() for match in re.finditer(r"[。！？；\n]+", text))
    cuts = sorted(cuts)
    section, priority, blocks, stack = "未识别章节", False, [], []
    for start, end in zip(cuts, cuts[1:]):
        if start in titles:
            title, level = titles[start]
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            section = " / ".join(t for _, t in stack)
            priority = any(PRIORITY.search(t) for _, t in stack)
        long = end - start > MAX_BLOCK
        cursor = start
        while cursor < end:
            stop = min(cursor + MAX_BLOCK, end)
            if stop < end:
                comma = text.rfind("，", cursor + MAX_BLOCK // 2, stop)
                if comma >= 0:
                    stop = comma + 1
            raw = text[cursor:stop]
            clean = clean_span(text, cursor, stop, noise)
            topics = [q for q, pattern in TOPICS.items() if pattern.search(clean)]
            blocks.append(dict(
                block_id=f"B{len(blocks)+1:05d}", start=cursor, end=stop, raw_text=raw,
                clean_text=clean, section=section, priority_section=priority,
                topics=topics, forward_hint=bool(FORWARD.search(clean)), risk_hint=bool(RISK.search(clean)),
                time_expressions=list(dict.fromkeys(TIME.findall(clean))),
                table_or_long_review=long or sum(c.isdigit() for c in clean) / max(len(clean), 1) > 0.30,
                continuation=long,
            ))
            cursor = stop
    return blocks, [dict(start=a, end=b, reason=why, raw_text=text[a:b]) for a, b, why in noise]


def select_blocks(blocks, short):
    """以高召回为先：主题、前瞻、风险、重点章节均保留，并带前后完整块。"""
    direct = {i for i, block in enumerate(blocks)
              if short or block["topics"] or block["forward_hint"] or block["risk_hint"] or block["priority_section"]}
    selected = set(direct)
    for i in direct:
        selected.update(j for j in (i - 1, i + 1) if 0 <= j < len(blocks))
    seen = {}
    for i, block in enumerate(blocks):
        clean = block["clean_text"]
        block["selected"] = i in selected and bool(clean)
        block["duplicate_of"] = seen.get(clean) if len(clean) >= 80 else None
        # 重复仍保留编号、章节与映射，LLM包只提示参见原块，不能让上下文消失。
        if len(clean) >= 80:
            seen.setdefault(clean, block["block_id"])
        if not clean:
            reason = "仅版式噪声"
        elif short:
            reason = "短文全文"
        elif i in direct:
            reason = "主题/前瞻/风险/重点章节候选"
        elif i in selected:
            reason = "相邻上下文"
        elif BOILERPLATE.search(clean):
            reason = "备用：宣传或制度候选，未作语义确认"
        elif HISTORICAL.search(clean):
            reason = "备用：历史信息候选，未作语义确认"
        else:
            reason = "备用：规则未命中，不能据此判为无关"
        block["selection_reason"] = reason
    return blocks


def block_text(block):
    body = block["clean_text"]
    if block["duplicate_of"]:
        body = f"【与 {block['duplicate_of']} 完全重复；不得重复计权】\n{body}"
    return f"[{block['block_id']} | {block['section']} | 原文{block['start']}:{block['end']}]\n{body}\n"


def packets(blocks):
    """按字符预算完整装块；切包时重叠前一块，保留跨包上下文。"""
    result, current = [], []
    size = 0
    seen = {}
    previous = None
    for block in blocks:
        entry = block_text(block)
        # 包内去重；跨包重新提供原文，保证独立调用时不会只有悬空引用。
        if block["clean_text"] in seen and len(block["clean_text"]) >= 80:
            entry = f"[{block['block_id']} | {block['section']}]\n与本包 {seen[block['clean_text']]} 完全重复，不重复计权。\n"
        if current and size + len(entry) > PACKET_CHARS:
            result.append("".join(current))
            current = [block_text(previous)]
            size = sum(map(len, current))
            seen = {}
            entry = block_text(block)
        current.append(entry)
        size += len(entry)
        seen.setdefault(block["clean_text"], block["block_id"])
        previous = block
    if current:
        result.append("".join(current))
    return result


def process_document(doc, out):
    text = doc["text"]
    doc_id = f"{doc['stock_code']}_{doc['report_period']}"
    folder = out / "documents" / doc_id
    folder.mkdir(parents=True)
    blocks, noise = make_blocks(text)
    select_blocks(blocks, len(text) <= SHORT_CHARS)
    meta = {key: str(doc.get(key, "")) for key in
            (*KEYS, "Coname", "source_path", "sha256", "publication_date", "pit_status", "sample_industry")}
    meta["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    meta["report_period_is_not_publication_date"] = True
    (folder / "original.txt").write_text(text, encoding="utf-8")
    (folder / "cleaned.txt").write_text("\n".join(b["clean_text"] for b in blocks if b["clean_text"]), encoding="utf-8")
    write_json(folder / "blocks.json", dict(metadata=meta, blocks=blocks, removed_noise=noise))
    chosen = [b for b in blocks if b["selected"]]
    backup = [b for b in blocks if not b["selected"] and b["clean_text"]]
    for kind, subset in (("candidate", chosen), ("backup", backup)):
        for number, content in enumerate(packets(subset), 1):
            preamble = json.dumps(meta, ensure_ascii=False) + f"\n文本类型={kind}；不是完整全文，不得仅据缺失判未提及。\n\n"
            (folder / f"{kind}_{number:03d}.txt").write_text(preamble + content, encoding="utf-8")
    question_index = {
        q: dict(block_ids=[b["block_id"] for b in blocks if q in b["topics"]],
                no_match_requires_full_review=not any(q in b["topics"] for b in blocks))
        for q in TOPICS
    }
    write_json(folder / "question_index.json", question_index)
    return dict(doc_id=doc_id, sample_reason=doc["sample_reason"], sample_industry=doc["sample_industry"],
                original_chars=len(text), cleaned_chars=sum(len(b["clean_text"]) for b in blocks),
                candidate_chars=sum(len(b["clean_text"]) for b in chosen), blocks=len(blocks),
                candidate_blocks=len(chosen), backup_blocks=len(backup), removed_noise=len(noise),
                table_or_long_review=sum(b["table_or_long_review"] for b in blocks),
                exact_duplicate_blocks=sum(bool(b["duplicate_of"]) for b in blocks))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-only", action="store_true")
    args = parser.parse_args()
    out = HERE / "结果" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out.mkdir(parents=True)
    # 留存本次规则与提示词快照；快照供追溯，重跑仍使用模块目录下的脚本。
    for name in ("prepare_text_pilot.py", "verify_pilot.py", "test_prepare_text_pilot.py", "LLM判读提示词.md"):
        (out / name).write_bytes((HERE / name).read_bytes())
    sample = sample_index()
    sample.to_csv(out / "sample_manifest.csv", index=False, encoding="utf-8-sig")
    documents = load_documents(sample)
    summaries = []
    for doc in documents:
        text = doc["text"]
        print(f"{doc['stock_code']} {doc['report_period']} {len(text):,}字 换行={text.count(chr(10))} {doc['sample_reason']}", flush=True)
        if not args.sample_only:
            summaries.append(process_document(doc, out))
    write_json(out / "run_manifest.json", dict(
        seed=SEED, source=str(SOURCE), sample_only=args.sample_only, sample_size=len(documents),
        index_sha256=file_hash(SOURCE / "text_index.csv"), script_sha256=file_hash(Path(__file__)),
        prompt_sha256=file_hash(HERE / "LLM判读提示词.md"),
        source_parquets={p: file_hash(SOURCE / p) for p in sorted(sample["parquet_path"].unique())},
        short_chars=SHORT_CHARS, max_block=MAX_BLOCK, packet_chars=PACKET_CHARS,
        model_called=False, pandas_version=pd.__version__, results=summaries,
    ))
    if summaries:
        pd.DataFrame(summaries).to_csv(out / "cleaning_metrics.csv", index=False, encoding="utf-8-sig")
    print(f"结果目录：{out}", flush=True)


if __name__ == "__main__":
    main()
