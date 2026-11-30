"""从原始文本反查股票面板，重点区分代码缺失和报告期早于面板起点。"""
from collections import Counter
from pathlib import Path
import json
import re
import sys

import pandas as pd


def main():
    base = Path(__file__).resolve().parents[2]
    result = Path(sys.argv[1])
    out = result / "代码变更核查"
    out.mkdir(exist_ok=True)
    source = base / "公司文本数据/CMDA_管理层讨论与分析_ALL"
    frames, sheets, files = [], [], []
    for path in sorted(source.glob("*/*.xlsx")):
        # 读取所有工作表，排除只读取第一页遗漏数据的可能。
        workbook = pd.read_excel(path, sheet_name=None, dtype=str)
        for name, frame in workbook.items():
            valid = frame["Scode"].str.fullmatch(r"\d{6}", na=False)
            sheets.append(dict(file=str(path.relative_to(base)), sheet=name, data_rows=int(valid.sum())))
            frames.append(frame.loc[valid, ["Scode", "Coname", "Anatime"]])
    for path in source.rglob("*"):
        if path.is_file():
            match = re.fullmatch(r"(\d{6})_(\d{4}-\d{2}-\d{2})\.txt", path.name, flags=re.IGNORECASE)
            if match:
                files.append((match[1], match[2]))
    texts = pd.concat(frames, ignore_index=True).rename(columns={"Scode": "stock_code", "Anatime": "report_period"})
    keys = list(zip(texts["stock_code"], texts["report_period"]))
    index = pd.read_csv(result / "text_index.csv", dtype={"stock_code": str})
    if Counter(keys) != Counter(files) or Counter(keys) != Counter(zip(index["stock_code"], index["report_period"])):
        raise ValueError("原始全部工作表、递归TXT清单、整理索引不一致")
    panel_root = base / "股票与上市公司_基本面数据/股票半年度面板"
    panel = pd.read_csv(panel_root / "结果/stock_halfyear.csv", usecols=["stock_code", "asof"], dtype=str)
    bounds = panel.groupby("stock_code")["asof"].agg(panel_first="min", panel_last="max")
    panel_keys = set(zip(panel["stock_code"], panel["asof"]))
    missing = texts.loc[[key not in panel_keys for key in keys]].merge(bounds, left_on="stock_code", right_index=True, how="left", validate="m:1")
    report_dates = pd.to_datetime(missing["report_period"], errors="coerce")
    missing["classification"] = "面板区间内缺同一期"
    missing.loc[report_dates.lt(pd.to_datetime(missing["panel_first"])), "classification"] = "文本早于该代码面板起点"
    missing.loc[report_dates.gt(pd.to_datetime(missing["panel_last"])), "classification"] = "文本晚于该代码面板终点"
    missing.loc[missing["panel_first"].isna(), "classification"] = "代码在面板完全不存在"
    bse = missing.loc[missing["stock_code"].str.startswith("920")].copy()
    company = pd.read_parquet(panel_root / "中间数据/公司文件111337729.parquet")
    bse = bse.merge(company[["Stkcd", "FormerCode", "Listdt"]], left_on="stock_code", right_on="Stkcd", how="left", validate="m:1")
    bse["report_before_company_listdate"] = pd.to_datetime(bse["report_period"]).lt(pd.to_datetime(bse["Listdt"], errors="coerce"))
    bse["old_code_same_period_in_panel"] = [key in panel_keys for key in zip(bse["FormerCode"], bse["report_period"])]
    for name, frame in [("文本反向未匹配全表.csv", missing), ("未匹配920文本逐条解释.csv", bse),
                         ("原始工作表完整性.csv", pd.DataFrame(sheets))]:
        frame.to_csv(out / name, index=False, encoding="utf-8-sig")
    summary = dict(raw_workbooks=len(set(x["file"] for x in sheets)), raw_sheets=len(sheets),
        raw_metadata_rows=len(texts), recursive_txt_files=len(files), source_index_keys_identical=True,
        unmatched_text_rows=len(missing), unmatched_920_rows=len(bse), unmatched_920_codes=bse["stock_code"].nunique(),
        unmatched_920_classification=bse["classification"].value_counts().to_dict(),
        unmatched_920_before_listdate=int(bse["report_before_company_listdate"].sum()),
        unmatched_920_old_code_matches=int(bse["old_code_same_period_in_panel"].sum()),
        unmatched_920_periods=bse["report_period"].value_counts().sort_index().to_dict())
    (out / "文本反向核查汇总.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(bse[["stock_code", "Coname", "report_period", "panel_first", "Listdt"]].head(10).to_string(index=False))


if __name__ == "__main__":
    main()
