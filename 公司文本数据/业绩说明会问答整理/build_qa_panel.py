"""按实际问答发生时间整理公司半年面板；保留原文件及全部原始问答。"""
from pathlib import Path
from datetime import datetime
import hashlib
import json

import openpyxl
import pandas as pd

BASE = Path(__file__).resolve().parents[2]
SOURCE = BASE / "公司文本数据/业绩说明会问答文本分析"
PANEL = BASE / "股票与上市公司_基本面数据/股票半年度面板/结果/stock_halfyear.csv"
FIELDS = {"Qcntet": "提问内容", "Qtm": "提问时间", "Atm": "回答时间", "Acntet": "回答内容"}
KEYS = ["stock_code", "asof"]


def csv(frame, path):
    frame.to_csv(path, index=False, encoding="utf-8-sig")


def half_end(dates):
    """半年内日期归入当年六月末或十二月末，缺失日期保持缺失。"""
    return dates.dt.year.astype("Int64").astype("string") + dates.dt.month.le(6).map(
        {True: "-06-30", False: "-12-31"}).where(dates.notna())


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    out = Path(__file__).parent / "结果" / datetime.now().strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True)
    parts, sources = [], []
    for path in sorted(SOURCE.glob("业绩说明会问答文本分析_*.xlsx")):
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)
        names = next(rows)
        # 依字段名选择需要的列；年份、问题序号和来源位置仅作核验。
        selected = ["Scode", "Year", "Qnumbr", *FIELDS]
        positions = [names.index(name) for name in selected]
        records = [tuple(row[pos] for pos in positions) for row in rows]
        workbook.close()
        frame = pd.DataFrame(records, columns=selected).rename(columns={"Scode": "stock_code", **FIELDS})
        frame["source_file"] = path.name
        frame["source_row"] = range(2, len(frame) + 2)
        sources.append(dict(file=path.name, sha256=digest(path), rows=len(frame)))
        parts.append(frame)
        print(f"已读取 {path.name}: {len(frame):,} 行", flush=True)
    raw = pd.concat(parts, ignore_index=True)
    # 中文说明行单独留档；不把异常股票代码伪装成合法代码。
    header = raw["stock_code"].eq("股票代码")
    csv(raw.loc[header], out / "剔除说明行.csv")
    raw = raw.loc[~header].copy()
    raw["stock_code"] = raw["stock_code"].astype("string")
    raw["valid_code"] = raw["stock_code"].str.fullmatch(r"\d{6}", na=False)
    for name in FIELDS.values():
        raw[name] = raw[name].astype("string")
    # 早期时间为“日期 起始时刻~结束时刻”，保留原字符串，仅提取明确日期。
    for label, field in [("question_day", "提问时间"), ("answer_day", "回答时间")]:
        raw[label] = pd.to_datetime(raw[field].str.extract(r"^(\d{4}-\d{2}-\d{2})(?:\s|$)", expand=False),
                                    format="%Y-%m-%d", errors="coerce")
    valid_dates = raw[["question_day", "answer_day"]].notna().all(axis=1)
    # 完整问答归入两者较晚日期所在半年，跨半年回答不会提前进入提问半年。
    raw["available_day"] = raw[["question_day", "answer_day"]].max(axis=1).where(valid_dates)
    raw["asof"] = half_end(raw["available_day"])
    raw["complete_text"] = raw[["提问内容", "回答内容"]].fillna("").apply(
        lambda col: col.str.strip().ne("")).all(axis=1)
    raw["answer_before_question"] = raw["answer_day"].lt(raw["question_day"])
    raw["cross_halfyear"] = half_end(raw["question_day"]).ne(half_end(raw["answer_day"])).fillna(False)
    raw["duplicate_four_fields"] = raw.duplicated(["stock_code", *FIELDS.values()], keep=False)
    raw["valid_for_grouping"] = raw["valid_code"] & valid_dates
    raw.to_parquet(out / "问答来源与核验.parquet", index=False, compression="zstd")
    # 主明细只含公司时间索引及四个原字段；不做文本改写或自动去重。
    raw[KEYS + list(FIELDS.values())].to_parquet(out / "问答逐条明细.parquet", index=False, compression="zstd")
    issues = (~raw["valid_for_grouping"] | ~raw["complete_text"] | raw["answer_before_question"] |
              raw["cross_halfyear"] | raw["duplicate_four_fields"])
    csv(raw.loc[issues], out / "异常问答核查.csv")
    usable = raw.loc[raw["valid_for_grouping"]].sort_values(
        ["stock_code", "asof", "available_day", "提问时间", "source_file", "source_row"], kind="stable")
    grouped = usable.groupby(KEYS, sort=True)
    # 四列列表的位置严格对应，JSON 可无损恢复换行、引号和空值。
    aggregated = grouped[list(FIELDS.values())].agg(
        lambda values: json.dumps(values.astype(object).where(values.notna(), None).tolist(),
                                  ensure_ascii=False)).reset_index()
    counts = grouped.agg(qa_count=("stock_code", "size"), complete_qa_count=("complete_text", "sum"),
                         first_day=("available_day", "min"), last_day=("available_day", "max")).reset_index()
    panel = pd.read_csv(PANEL, usecols=KEYS, dtype=str)
    if panel.duplicated(KEYS).any():
        raise ValueError("股票面板公司与半年键不唯一")
    matched = panel.merge(aggregated, on=KEYS, how="left", validate="1:1")
    matched.to_parquet(out / "公司半年度问答.parquet", index=False, compression="zstd")
    csv(matched, out / "公司半年度问答.csv")
    coverage = panel.merge(counts, on=KEYS, how="left", validate="1:1")
    coverage["has_qa"] = coverage["qa_count"].notna()
    coverage["has_complete_qa"] = coverage["complete_qa_count"].fillna(0).gt(0)
    # 计数为0仅指当前原始库中没有匹配记录，不能推断公司没有举办说明会。
    coverage[["qa_count", "complete_qa_count"]] = coverage[["qa_count", "complete_qa_count"]].fillna(0).astype(int)
    csv(coverage, out / "股票面板覆盖明细.csv")
    csv(coverage.loc[~coverage["has_qa"]], out / "股票面板未覆盖.csv")
    by_half = coverage.groupby("asof").agg(panel_rows=("stock_code", "size"),
        covered=("has_qa", "sum"), complete_covered=("has_complete_qa", "sum"), qa_count=("qa_count", "sum"))
    by_half["coverage"] = by_half["covered"] / by_half["panel_rows"]
    by_half["complete_coverage"] = by_half["complete_covered"] / by_half["panel_rows"]
    csv(by_half.reset_index(), out / "分半年度覆盖率.csv")
    by_company = coverage.groupby("stock_code").agg(panel_periods=("asof", "size"), covered_periods=("has_qa", "sum"))
    by_company["coverage"] = by_company["covered_periods"] / by_company["panel_periods"]
    csv(by_company.reset_index(), out / "分公司覆盖率.csv")
    reverse = counts.merge(panel.assign(in_panel=True), on=KEYS, how="left", validate="1:1")
    unmatched = reverse.loc[reverse["in_panel"].isna()].drop(columns="in_panel").copy()
    unmatched["reason"] = "该公司该半年不在股票面板"
    unmatched.loc[~unmatched["stock_code"].isin(panel["stock_code"]), "reason"] = "股票代码不在面板"
    unmatched.loc[~unmatched["asof"].between(panel["asof"].min(), panel["asof"].max()), "reason"] = "时间在面板区间外"
    csv(unmatched, out / "问答未匹配股票面板.csv")
    # 追溯输入哈希，分离库内覆盖、完整内容覆盖和时间异常。
    summary = dict(raw_qa=len(raw), source_files=sources, panel_sha256=digest(PANEL),
        source_companies=int(raw["stock_code"].nunique()), first_day=str(raw["available_day"].min()),
        last_day=str(raw["available_day"].max()), panel_rows=len(panel), panel_companies=int(panel["stock_code"].nunique()),
        panel_first=panel["asof"].min(), panel_last=panel["asof"].max(),
        covered=int(coverage["has_qa"].sum()), coverage=float(coverage["has_qa"].mean()),
        complete_covered=int(coverage["has_complete_qa"].sum()),
        covered_companies=int(coverage.loc[coverage["has_qa"], "stock_code"].nunique()),
        matched_qa=int(coverage["qa_count"].sum()), grouped_qa=len(usable), grouped_company_periods=len(counts),
        invalid_code=int((~raw["valid_code"]).sum()), invalid_dates=int((~valid_dates).sum()),
        incomplete_text=int((~raw["complete_text"]).sum()),
        answer_before_question=int(raw["answer_before_question"].sum()), cross_halfyear=int(raw["cross_halfyear"].sum()),
        duplicate_four_fields=int(raw["duplicate_four_fields"].sum()),
        removed_header_rows=int(header.sum()), unmatched_reasons=unmatched["reason"].value_counts().to_dict())
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    print(out, flush=True)


if __name__ == "__main__":
    main()
