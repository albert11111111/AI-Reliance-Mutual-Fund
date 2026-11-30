#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""项目目录整理与历史中间过程归档脚本。

设计原则：
1. 绝不删除或篡改任何原始文件与历史结果内容，所有整理均通过移动（move）或克隆复制（copy）完成。
2. 将根目录最终整理为清晰的四大核心数据集目录 + 一个「历史中间过程归档」目录：
   - 01_股票基本面及行情
   - 02_基金面板
   - 03_基金持仓
   - 04_公司文本指标
   - 历史中间过程归档
3. 保持「历史中间过程归档/01_核心构建流水线」内部各模块的相对路径关系完全不变，
   使原有的股票面板、基金复现面板、公司文本整理脚本无需改动即可原样运行。
4. 自动写出归档映射清单（JSON），支持 --dry-run 预览、--apply 执行、--restore 一键还原。
"""

import argparse
import json
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parent
ARCHIVE_DIR = ROOT / "历史中间过程归档"
PIPELINE_DIR = ARCHIVE_DIR / "01_核心构建流水线"
LEGACY_V1_DIR = ARCHIVE_DIR / "02_基金面板早期单步脚本与中间表"
EXPLORE_DIR = ARCHIVE_DIR / "03_重复与早期探索归档"
MANIFEST_PATH = ARCHIVE_DIR / "归档映射清单.json"

STOCK_OUT_DIR = ROOT / "01_股票基本面及行情"
FUND_OUT_DIR = ROOT / "02_基金面板"
HOLDING_OUT_DIR = ROOT / "03_基金持仓"
TEXT_OUT_DIR = ROOT / "04_公司文本指标"


def clone_or_copy_file(src: Path, dst: Path) -> None:
    """在 macOS APFS 上优先使用零额外空间的写时复制克隆（cp -c），失败则回退标准复制。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(["cp", "-c", str(src), str(dst)], capture_output=True)
    if result.returncode != 0:
        shutil.copy2(src, dst)


def move_entry(src: Path, dst: Path) -> None:
    """安全移动文件或目录，自动创建父目录并拒绝覆盖已有目标。"""
    if dst.exists():
        raise FileExistsError(f"目标路径已存在，拒绝覆盖：{dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))


def build_operation_plan() -> list[dict[str, str]]:
    """构建完整的整理与归档操作列表（按执行先后顺序排列）。"""
    ops: list[dict[str, str]] = []

    def add_op(action: str, rel_src: str, rel_dst: str, note: str) -> None:
        src_path = ROOT / rel_src
        if src_path.exists():
            ops.append({"action": action, "source": rel_src, "target": rel_dst, "note": note})

    # 一、先提取四大核心数据集的干净成品表（复制保留原构建流水线依赖，或直接移动根目录成品）
    # 1. 01_股票基本面及行情（从股票半年度面板复制成品，保留原路径供下游文本脚本和验收脚本读取）
    stock_res_base = "股票与上市公司_基本面数据/股票半年度面板/结果"
    for filename in [
        "stock_halfyear.parquet",
        "stock_halfyear.csv",
        "stock_holding_controls.parquet",
        "stock_holding_controls.csv",
        "stock_code_bridge.csv",
    ]:
        add_op(
            "copy",
            f"{stock_res_base}/{filename}",
            f"01_股票基本面及行情/{filename}",
            "股票半年度面板与持仓匹配控制变量成品表",
        )
    add_op(
        "copy",
        "股票与上市公司_基本面数据/股票半年度面板/中间数据/股票月度行情.parquet",
        "01_股票基本面及行情/股票月度行情.parquet",
        "清洗后的A股月度回报与市值底表",
    )

    # 2. 02_基金面板（直接移动根目录下的最终成品宽表；replication/结果 内仍保留复现副本）
    for filename in [
        "基金名单_fundid_date_TotalEquity_Holder_BuySell_Fee_Manager_Alpha_Controls_Eval.xlsx",
        "基金名单_fundid_date_TotalEquity_Holder_BuySell_Fee_Manager_Alpha_Controls_Eval_wind.xlsx",
        "基金名单_wind.xlsx",
    ]:
        add_op("move", filename, f"02_基金面板/{filename}", "基金半年度面板成品宽表及名单")

    # 3. 03_基金持仓（复制已关联的半年末持仓 Parquet 与代码映射，移动样本基金持仓原始 Excel）
    add_op(
        "copy",
        "面板数据整合/基金半年关联明细/基金股票持仓_已关联.parquet",
        "03_基金持仓/基金股票持仓_半年末全市场已关联.parquet",
        "CSMAR半年末持仓关联底表（使用时须筛选 ReportTypeID 为 5 或 6）",
    )
    add_op(
        "copy",
        "面板数据整合/关联明细/持仓证券代码映射.parquet",
        "03_基金持仓/持仓证券代码映射.parquet",
        "持仓证券代码与各市场明细表的映射索引",
    )
    add_op(
        "move",
        "股票投资明细表",
        "03_基金持仓/股票投资明细表",
        "样本基金导出的CSMAR股票投资明细Excel分卷",
    )

    # 4. 04_公司文本指标（移动根目录下的 LLM 经营信号面板与提取脚本，复制整理好的语料索引与问答面板）
    add_op(
        "move",
        "面板汇总_全部年份.parquet",
        "04_公司文本指标/面板汇总_全部年份.parquet",
        "Qwen3.5-9B提取的MD&A十项经营信号面板（2015-2025全量 + 2001试跑4条）",
    )
    add_op(
        "move",
        "qwen_9b_gemini.py",
        "04_公司文本指标/qwen_9b_gemini.py",
        "公司文本10项具象经营信号LLM提取脚本",
    )
    mda_res_base = "公司文本数据/公司半年度文本整理/结果/20261111_221129"
    add_op(
        "copy",
        f"{mda_res_base}/text_index.csv",
        "04_公司文本指标/MD&A语料全样本索引_text_index.csv",
        "2001-2025年管理层讨论与分析语料索引表",
    )
    add_op(
        "copy",
        f"{mda_res_base}/stock_text_same_period.csv",
        "04_公司文本指标/股票面板同期MD&A匹配表_stock_text_same_period.csv",
        "与股票半年度面板同行同顺序的同期MD&A匹配索引（非PIT披露日对齐）",
    )
    qa_res_base = "公司文本数据/业绩说明会问答整理/结果/20261111_233432"
    add_op(
        "copy",
        f"{qa_res_base}/公司半年度问答.parquet",
        "04_公司文本指标/公司半年度问答.parquet",
        "按实际问答日期归入自然半年的业绩说明会问答面板（对齐股票面板120,977行）",
    )

    # 二、先归档公司文本模块内部的早期诊断与调试时间戳目录，再整体迁入核心构建流水线
    add_op(
        "move",
        "公司文本数据/公司半年度文本整理/结果/20261111_221003",
        "历史中间过程归档/03_重复与早期探索归档/公司文本早期试跑结果/公司半年度文本整理_首次编码诊断_20261111_221003",
        "MD&A首次编码诊断目录（已被20261111_221129正式版替代）",
    )
    add_op(
        "move",
        "公司文本数据/业绩说明会问答整理/结果/20261111_225445",
        "历史中间过程归档/03_重复与早期探索归档/公司文本早期试跑结果/业绩说明会问答整理_首次运行_20261111_225445",
        "问答整理首次运行目录（已被20261111_233432精简重建版替代）",
    )
    for debug_run in [
        "20261115_172543_819264",
        "20261115_172805_764724",
        "20261115_173035_428950",
        "20261115_173155_213919",
    ]:
        add_op(
            "move",
            f"公司文本数据/公司文本LLM清洗/结果/{debug_run}",
            f"历史中间过程归档/03_重复与早期探索归档/公司文本早期试跑结果/公司文本LLM清洗_调试迭代/{debug_run}",
            "LLM文本清洗试点早期调试迭代（最终版为20261115_173858_912352）",
        )

    # 三、将五大核心构建工程保持原有并列相对位置，整体移入「01_核心构建流水线」
    for module_dir in [
        "股票与上市公司_基本面数据",
        "replication",
        "公司文本数据",
        "CSMAR原始数据",
        "面板数据整合",
    ]:
        add_op(
            "move",
            module_dir,
            f"历史中间过程归档/01_核心构建流水线/{module_dir}",
            "保留完整原始包、中间缓存、核验报告与可复现构建脚本",
        )

    # 四、归档根目录下早期的 v1 基金面板单步构建脚本、分步中间 Excel 及原始分片（已被 replication 完整替代）
    v1_scripts_and_docs = [
        "README.md",
        "__pycache__",
        "build_controls.py",
        "build_fundid_date.py",
        "build_rf_monthly.py",
        "excel_style.py",
        "merge_alpha.py",
        "merge_buy_sell_zero.py",
        "merge_ch_factors.py",
        "merge_evaluation.py",
        "merge_fee.py",
        "merge_ff_factors.py",
        "merge_fund_manager.py",
        "merge_holder_ratio.py",
        "merge_total_equity.py",
        "rolling_alpha.py",
    ]
    for item in v1_scripts_and_docs:
        add_op(
            "move",
            item,
            f"历史中间过程归档/02_基金面板早期单步脚本与中间表/{item}",
            "早期单步基金面板脚本与旧版说明（已被 replication 三步流水线替代）",
        )

    v1_intermediate_excels = [
        "基金名单.xlsx",
        "基金名单_fundid_date.xlsx",
        "基金名单_fundid_date_TotalEquity.xlsx",
        "基金名单_fundid_date_TotalEquity_Holder.xlsx",
        "基金名单_fundid_date_TotalEquity_Holder_BuySell.xlsx",
        "基金名单_fundid_date_TotalEquity_Holder_BuySell_Fee.xlsx",
        "基金名单_fundid_date_TotalEquity_Holder_BuySell_Fee_Manager.xlsx",
        "基金名单_fundid_date_TotalEquity_Holder_BuySell_Fee_Manager_Alpha.xlsx",
        "基金名单_fundid_date_TotalEquity_Holder_BuySell_Fee_Manager_Alpha_Controls.xlsx",
        "基金size.xlsx",
        "机构持有占比.xlsx",
        "换手率计算.xlsx",
        "费用.xlsx",
        "Fund_FundManager.xlsx",
        "无风险利率.xlsx",
        "无风险利率_月度.xlsx",
        "月度净值.xlsx",
        "月度净值_rf.xlsx",
        "月度净值_rf_三因子.xlsx",
        "月度净值_rf_四因子.xlsx",
        "月度净值_rf_五因子.xlsx",
        "月度净值_rf_CH3.xlsx",
        "月度净值_rf_CH4.xlsx",
        "滚动alpha_CAPM.xlsx",
        "滚动alpha_三因子.xlsx",
        "滚动alpha_四因子.xlsx",
        "滚动alpha_五因子.xlsx",
        "滚动alpha_CH3.xlsx",
        "滚动alpha_CH4.xlsx",
    ]
    for item in v1_intermediate_excels:
        add_op(
            "move",
            item,
            f"历史中间过程归档/02_基金面板早期单步脚本与中间表/{item}",
            "早期基金面板逐步拼接中间表与源表（replication 内已有完整副本）",
        )

    v1_factor_and_eval_dirs = [
        "Carhart四因子080749357(仅供上海交通大学使用)",
        "CH因子_鸣石_20261103",
        "三因子模型指标(月)133509346(仅供上海交通大学使用)",
        "五因子模型指标(月)133455709(仅供上海交通大学使用)",
    ]
    for eval_dir in sorted(ROOT.glob("基金日净值近半年评价文件*")):
        v1_factor_and_eval_dirs.append(eval_dir.name)
    for item in v1_factor_and_eval_dirs:
        add_op(
            "move",
            item,
            f"历史中间过程归档/02_基金面板早期单步脚本与中间表/{item}",
            "早期基金面板因子与评价原始目录（replication/原始数据 内已有完整副本）",
        )

    # 五、归档重复原始包、早期外部研究数据、辅助核查与数据库说明书
    explore_items = [
        ("股票与上市公司_20261105", "股票与上市公司_20261105", "与股票与上市公司_基本面数据内19个ZIP完全重复（SHA-256一致）"),
        ("data", "早期外部研究数据/data", "旧课题2010-2023行业预测回归面板（回归三_0201.csv）"),
        ("data说明", "早期外部研究数据/data说明", "旧面板数据说明文件"),
        ("Wind提取", "Wind提取", "前期Wind数据提取表头模板与说明"),
        ("名单CSMAR匹配", "名单CSMAR匹配", "前期基金名单与CSMAR主体/份额代码匹配中间核查表"),
        ("review_20261103_time_alignment", "review_20261103_time_alignment", "2026-11-03基金面板时间对齐与业绩口径审查记录"),
        ("基金文本数据", "基金文本数据", "Wind导出的基金季度/年度展望原始Excel（尚未提取面板指标）"),
    ]
    for src_name, dst_sub, note in explore_items:
        add_op("move", src_name, f"历史中间过程归档/03_重复与早期探索归档/{dst_sub}", note)

    for pdf_path in sorted(ROOT.glob("*.pdf")):
        add_op(
            "move",
            pdf_path.name,
            f"历史中间过程归档/03_重复与早期探索归档/数据库说明书/{pdf_path.name}",
            "CSMAR数据库说明书文档",
        )

    return ops


def apply_plan() -> None:
    """执行目录整理与归档，并写出完整的可逆映射清单。"""
    if MANIFEST_PATH.exists():
        raise FileExistsError(f"归档映射清单已存在，请勿重复运行：{MANIFEST_PATH}")

    ops = build_operation_plan()
    if not ops:
        print("没有检测到需要整理或归档的文件。")
        return

    for directory in [STOCK_OUT_DIR, FUND_OUT_DIR, HOLDING_OUT_DIR, TEXT_OUT_DIR, PIPELINE_DIR, LEGACY_V1_DIR, EXPLORE_DIR]:
        directory.mkdir(parents=True, exist_ok=True)

    executed: list[dict[str, str]] = []
    for item in ops:
        src = ROOT / item["source"]
        dst = ROOT / item["target"]
        if item["action"] == "copy":
            clone_or_copy_file(src, dst)
        elif item["action"] == "move":
            move_entry(src, dst)
        else:
            raise ValueError(f"未知操作类型：{item['action']}")
        executed.append(item)

    manifest = {
        "total_operations": len(executed),
        "copy_count": sum(1 for x in executed if x["action"] == "copy"),
        "move_count": sum(1 for x in executed if x["action"] == "move"),
        "operations": executed,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"整理完成：共执行 {len(executed)} 项操作（复制 {manifest['copy_count']} 项，归档移动 {manifest['move_count']} 项）。")
    print(f"映射清单已保存至：{MANIFEST_PATH.relative_to(ROOT)}")


def restore_from_manifest() -> None:
    """根据归档映射清单逆序完整还原目录结构。"""
    if not MANIFEST_PATH.exists():
        raise FileNotFoundError(f"找不到归档映射清单：{MANIFEST_PATH}")

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    operations = manifest.get("operations", [])
    for item in reversed(operations):
        src = ROOT / item["source"]
        dst = ROOT / item["target"]
        if item["action"] == "move":
            if dst.exists():
                move_entry(dst, src)
        elif item["action"] == "copy":
            if dst.exists() and src.exists():
                dst.unlink()

    MANIFEST_PATH.unlink()
    print(f"已逆序还原全部 {len(operations)} 项路径操作。")


def main() -> None:
    parser = argparse.ArgumentParser(description="整理四大核心数据集并归档中间过程")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="仅预览将要执行的移动与复制清单，不改动磁盘")
    group.add_argument("--apply", action="store_true", help="执行目录整理与归档，并生成可逆清单")
    group.add_argument("--restore", action="store_true", help="按归档映射清单逆序还原回整理前路径")
    args = parser.parse_args()

    if args.dry_run:
        ops = build_operation_plan()
        print(f"预览：共 {len(ops)} 项操作")
        for idx, item in enumerate(ops, start=1):
            print(f"[{idx:02d}] {item['action'].upper():4s} | {item['source']} -> {item['target']}")
    elif args.apply:
        apply_plan()
    elif args.restore:
        restore_from_manifest()


if __name__ == "__main__":
    main()
