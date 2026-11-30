"""区分文本缺失与财报公告缺失，并用同公司同年配对比较半年报和年报。"""
from pathlib import Path
import sys
import pandas as pd


def main():
    out = Path(sys.argv[1])
    base = Path(__file__).resolve().parents[2]
    stock_root = base / "股票与上市公司_基本面数据/股票半年度面板"
    matched = pd.read_csv(out / "stock_text_same_period.csv", dtype={"stock_code": str})
    matched = matched.loc[matched["asof"].between("2010-01-01", "2025-12-31")].copy()
    reports = pd.read_parquet(stock_root / "中间数据/年、中、季报基本情况文件114653443.parquet")
    reports = reports.loc[reports["Reptyp"].isin(["2", "4"])].rename(columns={"Stkcd": "stock_code", "Accper": "asof"})
    # 同一期即使有多个版本也只用于证明存在公告记录，不据此认定文本版本可得日。
    reports = reports.groupby(["stock_code", "asof"], as_index=False).agg(
        report_rows=("Reptyp", "size"), announcement=("Annodt", "min"))
    matched = matched.merge(reports, on=["stock_code", "asof"], how="left", validate="1:1")
    matched["has_report_record"] = matched["report_rows"].notna()
    matched["valid_announcement"] = (pd.to_datetime(matched["announcement"], errors="coerce") >
                                        pd.to_datetime(matched["asof"]))
    matched["year"] = matched["asof"].str[:4]
    matched["half"] = matched["asof"].str[5:]
    matched["missing_text"] = ~matched["has_text_same_period"]
    matched["missing_with_report"] = matched["missing_text"] & matched["has_report_record"]
    matched["missing_with_announcement"] = matched["missing_text"] & matched["valid_announcement"]
    matched["code_prefix"] = matched["stock_code"].str[:3]
    prefix = matched.groupby(["year", "half", "code_prefix"]).agg(
        rows=("stock_code", "size"), texts=("has_text_same_period", "sum"))
    prefix["missing"] = prefix["rows"] - prefix["texts"]
    prefix["coverage"] = prefix["texts"] / prefix["rows"]
    prefix.reset_index().to_csv(out / "代码段分期覆盖率.csv", index=False, encoding="utf-8-sig")
    source_root = base / "公司文本数据/CMDA_管理层讨论与分析_ALL"
    raw_counts = []
    for year in [2022, 2023, 2024, 2025]:
        raw = pd.read_excel(source_root / str(year) / f"管理层讨论与分析_{year}.xlsx", dtype=str)
        for half in ["06-30", "12-31"]:
            subset = raw.loc[raw["Anatime"].eq(f"{year}-{half}")]
            raw_counts.append(dict(year=year, half=half,
                prefix920_rows=int(subset["Scode"].str.startswith("920").sum()),
                former_prefix_rows=int(subset["Scode"].str.startswith(("43", "83", "87")).sum()),
                pingan_rows=int(subset["Scode"].eq("000001").sum())))
    pd.DataFrame(raw_counts).to_csv(out / "原始Excel代码段核查.csv", index=False, encoding="utf-8-sig")
    for groups, name in [(["half"], "半年与年报总体比较.csv"), (["year", "half"], "半年与年报逐年比较.csv")]:
        summary = matched.groupby(groups).agg(rows=("stock_code", "size"), texts=("has_text_same_period", "sum"),
            missing=("missing_text", "sum"), missing_with_report=("missing_with_report", "sum"),
            missing_with_valid_announcement=("missing_with_announcement", "sum"))
        summary["coverage"] = summary["texts"] / summary["rows"]
        summary.reset_index().to_csv(out / name, index=False, encoding="utf-8-sig")
        print(summary.to_string())
    pairs = matched.pivot(index=["stock_code", "year"], columns="half", values="has_text_same_period").dropna()
    counts = pairs.groupby(["06-30", "12-31"]).size().rename("company_years").reset_index()
    counts.to_csv(out / "同公司同年配对比较.csv", index=False, encoding="utf-8-sig")
    print("paired", len(pairs), counts.to_string(index=False))
    missing = matched.loc[matched["missing_text"]].copy()
    index = pd.read_csv(out / "text_index.csv", dtype={"stock_code": str})
    names = index.sort_values("report_period").drop_duplicates("stock_code", keep="last")[["stock_code", "Coname"]]
    missing = missing.drop(columns="Coname").merge(names, on="stock_code", how="left", validate="m:1")
    cols = ["stock_code", "Coname", "asof", "announcement", "has_report_record", "valid_announcement"]
    missing[cols].to_csv(out / "缺文本记录的财报公告核对.csv", index=False, encoding="utf-8-sig")
    print("2022 halfyear missing examples", missing.loc[missing["asof"].eq("2022-06-30"), cols].head(15).to_string(index=False))
    # 同公司同年配对数须等于两期股票面板键集合的交集。
    half_sets = [set(zip(d["stock_code"], d["year"])) for _, d in matched.groupby("half")]
    if len(pairs) != len(half_sets[0] & half_sets[1]):
        raise ValueError("公司年度配对核验失败")


if __name__ == "__main__":
    main()
