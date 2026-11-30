"""从原始行情压缩包及全部文本年度表核查代码追溯口径，不改写输入数据。"""
from pathlib import Path
from zipfile import ZipFile
import hashlib
import json
import sys
import pandas as pd


def save(frame, out, name):
    frame.to_csv(out / name, index=False, encoding="utf-8-sig")


def main():
    base = Path(__file__).resolve().parents[2]
    out = Path(sys.argv[1]) / "代码变更核查"
    out.mkdir(exist_ok=True)
    stock_root = base / "股票与上市公司_基本面数据"
    cache = stock_root / "股票半年度面板/中间数据"
    company = pd.read_parquet(cache / "公司文件111337729.parquet")
    company_info = json.loads((cache / "公司文件111337729.json").read_text())
    with ZipFile(stock_root / company_info["source"]) as archive:
        members = [n for n in archive.namelist() if n.endswith(".csv")]
        with archive.open(members[0]) as stream:
            company_names = pd.read_csv(stream, dtype=str, usecols=["Stkcd", "Conme", "Stknme"])
    aliases = company.loc[company["FormerCode"].notna(), ["Stkcd", "FormerCode", "Markettype"]].rename(
        columns={"Stkcd": "new_code", "FormerCode": "old_code"})
    raw_info = json.loads((cache / "月个股回报率文件114059067.json").read_text())
    raw_zip = stock_root / raw_info["source"]
    digest = hashlib.sha256(raw_zip.read_bytes()).hexdigest()
    if digest != raw_info["sha256"]:
        raise ValueError("原始行情包与缓存记录的哈希不一致")
    with ZipFile(raw_zip) as archive:
        with archive.open("TRD_Mnth.csv") as stream:
            raw = pd.read_csv(stream, dtype=str, usecols=["Stkcd", "Trdmnt", "Markettype"])
    raw = raw.loc[raw["Stkcd"].str.fullmatch(r"\d{6}", na=False)]
    cached = pd.read_parquet(cache / "月个股回报率文件114059067.parquet", columns=raw.columns.tolist())
    sort_cols = ["Stkcd", "Trdmnt", "Markettype"]
    if not raw.sort_values(sort_cols).reset_index(drop=True).equals(cached.sort_values(sort_cols).reset_index(drop=True)):
        raise ValueError("原始行情与缓存代码/日期/市场不一致")
    print("原始行情与缓存逐行一致", len(raw), flush=True)
    source = base / "公司文本数据/CMDA_管理层讨论与分析_ALL"
    frames, file_codes = [], []
    for folder in sorted(p for p in source.iterdir() if p.is_dir() and p.name.isdigit()):
        frame = pd.read_excel(folder / f"管理层讨论与分析_{folder.name}.xlsx", dtype=str)
        frames.append(frame.loc[frame["Scode"].str.fullmatch(r"\d{6}", na=False), ["Scode", "Coname", "Anatime"]])
        file_codes.extend(p.name.split("_")[0] for p in (folder / "文本").glob("*.txt"))
    texts = pd.concat(frames, ignore_index=True).rename(columns={"Scode": "stock_code", "Anatime": "period"})
    panel = pd.read_csv(stock_root / "股票半年度面板/结果/stock_halfyear.csv", usecols=["stock_code", "asof"], dtype=str)
    panel["stock_code"] = panel["stock_code"].str.zfill(6)
    for data, code_col, date_col, label in [(raw, "Stkcd", "Trdmnt", "raw_monthly"),
        (texts, "stock_code", "period", "raw_text"), (panel, "stock_code", "asof", "panel")]:
        stats = data.groupby(code_col).agg(first=(date_col, "min"), last=(date_col, "max"), rows=(date_col, "size"))
        for side in ["old", "new"]:
            aliases = aliases.merge(stats.add_prefix(f"{label}_{side}_"), left_on=f"{side}_code", right_index=True, how="left", validate="m:1")
    names = texts.sort_values("period").groupby("stock_code")["Coname"].last()
    aliases["source_name"] = aliases["new_code"].map(names)
    bse = aliases.loc[aliases["new_code"].str.startswith("920") & aliases["Markettype"].eq("64")].copy()
    save(aliases, out, "全部曾用代码两侧覆盖.csv")
    save(bse, out, "北交所248对代码两侧覆盖.csv")
    bse_codes = set(bse["new_code"])
    # 保留面板原键，只探查旧码能否补回缺失；不将非北交所换股等复杂事件自动拼接。
    text_keys = set(zip(texts["stock_code"], texts["period"]))
    missing = panel.loc[[key not in text_keys for key in zip(panel["stock_code"], panel["asof"])]].copy()
    candidate = missing.merge(aliases[["new_code", "old_code", "Markettype"]], left_on="stock_code", right_on="new_code", how="inner")
    candidate["old_code_same_period_exists"] = [key in text_keys for key in zip(candidate["old_code"], candidate["asof"])]
    save(candidate, out, "按曾用代码补匹配候选.csv")
    reverse_candidate = missing.merge(aliases[["new_code", "old_code", "Markettype"]], left_on="stock_code", right_on="old_code", how="inner")
    reverse_candidate["new_code_same_period_exists"] = [key in text_keys for key in zip(reverse_candidate["new_code"], reverse_candidate["asof"])]
    save(reverse_candidate, out, "面板旧码对文本新码候选.csv")
    # 改码窗口可能同时存在新旧证券行；不能直接复制文本后按两家公司计算。
    issues = reverse_candidate.loc[reverse_candidate["new_code_same_period_exists"]]
    issue_keys = set(zip(issues["stock_code"], issues["asof"])) | set(zip(issues["new_code"], issues["asof"]))
    detail_cols = ["stock_code", "asof", "observed_months", "return_months", "price", "ret6m", "code_change_review"]
    panel_details = pd.read_csv(stock_root / "股票半年度面板/结果/stock_halfyear.csv", usecols=detail_cols, dtype={"stock_code": str})
    save(panel_details.loc[[key in issue_keys for key in zip(panel_details["stock_code"], panel_details["asof"])]], out, "改码候选的新旧面板行.csv")
    # 名称只作为核查线索：查同公司在其他期出现过的简称，不把同名直接当实体映射。
    text_names = texts.assign(name_norm=texts["Coname"].str.replace(r"\s+", "", regex=True))
    name_bridge = text_names.loc[text_names["stock_code"].isin(bse_codes), ["stock_code", "name_norm"]].drop_duplicates()
    probes = missing.loc[missing["stock_code"].isin(bse_codes)].merge(name_bridge, on="stock_code")
    probes = probes.merge(text_names, left_on=["asof", "name_norm"], right_on=["period", "name_norm"], suffixes=("_panel", "_text"))
    full_names = company_names.set_index("Stkcd")["Conme"]
    probes["panel_company_full_name"] = probes["stock_code_panel"].map(full_names)
    probes["text_company_full_name"] = probes["stock_code_text"].map(full_names)
    save(probes, out, "北交所缺失期同名异码候选.csv")
    annual = texts.assign(prefix=texts["stock_code"].str[:3]).groupby(["period", "prefix"]).size().rename("rows").reset_index()
    save(annual, out, "原始文本各期代码前缀.csv")
    relevant = panel.loc[panel["stock_code"].str.startswith("920")].copy()
    relevant["new_code_match"] = [key in text_keys for key in zip(relevant["stock_code"], relevant["asof"])]
    old_map = bse.set_index("new_code")["old_code"]
    relevant["old_code"] = relevant["stock_code"].map(old_map)
    relevant["old_code_match"] = [key in text_keys for key in zip(relevant["old_code"], relevant["asof"])]
    grouped = relevant.groupby("asof").agg(panel_rows=("stock_code", "size"), new_matches=("new_code_match", "sum"), old_matches=("old_code_match", "sum"))
    save(grouped.reset_index(), out, "北交所各期新旧码匹配.csv")
    summary = dict(raw_zip_sha256=digest, raw_monthly_cache_identical=True, alias_pairs=len(aliases),
        bse_alias_pairs=len(bse), bse_old_codes_in_raw_text=int(texts["stock_code"].isin(bse["old_code"]).sum()),
        bse_old_codes_in_txt_filenames=int(pd.Series(file_codes).isin(bse["old_code"]).sum()),
        bse_old_codes_in_raw_monthly=int(raw["Stkcd"].isin(bse["old_code"]).sum()),
        bse_new_codes_with_text=int(bse["raw_text_new_rows"].notna().sum()),
        bse_same_name_other_code_candidates=len(probes),
        old_code_match_additions=int(candidate["old_code_same_period_exists"].sum()),
        new_code_match_candidates=int(reverse_candidate["new_code_same_period_exists"].sum()),
        bse_old_code_match_additions=int(candidate.loc[candidate["new_code"].isin(bse_codes), "old_code_same_period_exists"].sum()))
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(grouped.to_string())
    print("非北交所可补匹配候选", candidate.loc[candidate["old_code_same_period_exists"]].to_string(index=False))
    print("面板旧码对文本新码候选", reverse_candidate.loc[reverse_candidate["new_code_same_period_exists"]].to_string(index=False))
    print(bse.loc[bse["new_code"].isin(["920799", "920819", "920123", "920496"]),
        ["old_code", "new_code", "source_name", "raw_monthly_new_first", "raw_text_new_first", "raw_text_old_rows"]].to_string(index=False))


if __name__ == "__main__":
    main()
