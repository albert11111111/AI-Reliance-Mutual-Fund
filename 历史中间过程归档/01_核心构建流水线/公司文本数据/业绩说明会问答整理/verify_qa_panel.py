"""独立核验保存后的数据、列表对应关系和半年边界；不修改构建结果。"""
from pathlib import Path
import json
import sys

import pandas as pd
import openpyxl
from build_qa_panel import FIELDS, KEYS, SOURCE, half_end


def main():
    out = Path(sys.argv[1])
    dates = pd.to_datetime(pd.Series(["2024-06-30", "2024-07-01", "2024-12-31", "2025-01-01", None]))
    expected = pd.Series(["2024-06-30", "2024-12-31", "2024-12-31", "2025-06-30", pd.NA], dtype="string")
    pd.testing.assert_series_equal(half_end(dates), expected)
    raw = pd.read_parquet(out / "问答来源与核验.parquet")
    detail = pd.read_parquet(out / "问答逐条明细.parquet")
    pd.testing.assert_frame_equal(detail, raw[KEYS + list(FIELDS.values())])
    source_checks = 0
    for path in sorted(SOURCE.glob("业绩说明会问答文本分析_*.xlsx")):
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        rows = workbook.active.iter_rows(max_row=5, values_only=True)
        names = next(rows)
        next(rows)  # 中文字段说明行
        for row_number, row in enumerate(rows, start=3):
            original_row = dict(zip(names, row))
            saved = raw.loc[raw["source_file"].eq(path.name) & raw["source_row"].eq(row_number)].iloc[0]
            for source_name, target_name in FIELDS.items():
                if saved[target_name] != original_row[source_name]:
                    raise ValueError("Excel原文抽查未通过")
            source_checks += 1
        workbook.close()
    panel = pd.read_parquet(out / "公司半年度问答.parquet")
    original = pd.read_csv(Path(__file__).resolve().parents[2] /
        "股票与上市公司_基本面数据/股票半年度面板/结果/stock_halfyear.csv", usecols=KEYS, dtype=str)
    pd.testing.assert_frame_equal(panel[KEYS], original)
    coverage = pd.read_csv(out / "股票面板覆盖明细.csv", dtype={"stock_code": str})
    by_half = pd.read_csv(out / "分半年度覆盖率.csv")
    usable = raw.loc[raw["valid_for_grouping"]]
    counts = usable.groupby(KEYS).size()
    aligned = original.merge(counts.rename("count").reset_index(), on=KEYS, how="left")
    if aligned["count"].sum() != coverage["qa_count"].sum() or by_half["covered"].sum() != coverage["has_qa"].sum():
        raise ValueError("公司半年计数或覆盖数未对平")
    if not (usable["question_day"].le(pd.to_datetime(usable["asof"])) &
            usable["answer_day"].le(pd.to_datetime(usable["asof"]))).all():
        raise ValueError("问答进入了早于其发生时间的半年")
    # 全量核对四列列表长度，防止聚合后问题和回答错位。
    for field in FIELDS.values():
        lengths = panel[field].map(lambda value: len(json.loads(value)) if pd.notna(value) else 0)
        if lengths.tolist() != coverage["qa_count"].tolist():
            raise ValueError(f"{field} 列表长度与原始问答数不一致")
    # 首中末及跨半年组逐字比较，核查排序和原文均保持不变。
    covered = panel.loc[panel["提问内容"].notna()]
    sample_keys = covered.iloc[[0, len(covered) // 2, -1]][KEYS]
    cross = usable.loc[usable["cross_halfyear"], KEYS].drop_duplicates().head(3)
    sample_keys = pd.concat([sample_keys, cross]).drop_duplicates()
    tested = 0
    for key in sample_keys.itertuples(index=False, name=None):
        source = usable.loc[usable["stock_code"].eq(key[0]) & usable["asof"].eq(key[1])].sort_values(
            ["stock_code", "asof", "available_day", "提问时间", "source_file", "source_row"], kind="stable")
        target = covered.loc[covered["stock_code"].eq(key[0]) & covered["asof"].eq(key[1])]
        if target.empty:
            continue
        for field in FIELDS.values():
            expected_values = source[field].astype(object).where(source[field].notna(), None).tolist()
            if json.loads(target.iloc[0][field]) != expected_values:
                raise ValueError(f"{key} 的 {field} 原文或顺序改变")
        tested += 1
    print(json.dumps({"status": "passed", "detail_rows": len(detail), "panel_rows": len(panel),
                      "excel_rows_checked": source_checks, "all_list_lengths_checked": True,
                      "exact_text_groups_checked": tested}, ensure_ascii=False))


if __name__ == "__main__":
    main()
