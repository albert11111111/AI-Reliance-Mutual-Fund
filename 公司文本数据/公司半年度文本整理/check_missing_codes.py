"""按代码和代码×报告期分别核对缺失，避免把缺期当成公司完全缺失。"""
from pathlib import Path
import json
import sys

import pandas as pd


def main():
    out = Path(sys.argv[1])
    base = Path(__file__).resolve().parents[2]
    index = pd.read_csv(out / "text_index.csv", dtype={"stock_code": str})
    panel = pd.read_csv(base / "股票与上市公司_基本面数据/股票半年度面板/结果/stock_halfyear.csv",
                        usecols=["stock_code", "asof"], dtype=str)
    panel["stock_code"] = panel["stock_code"].str.zfill(6)
    texts = index.loc[index["text_present"]].sort_values(["stock_code", "report_period"])
    if texts.duplicated(["stock_code", "report_period"]).any() or panel.duplicated(["stock_code", "asof"]).any():
        raise ValueError("来源主键不唯一")
    joined = panel.merge(texts[["stock_code", "report_period"]], how="left",
                         left_on=["stock_code", "asof"], right_on=["stock_code", "report_period"], validate="1:1")
    joined["matched"] = joined["report_period"].notna()
    last_period = texts["report_period"].max()
    joined["common_period"] = joined["asof"].between(texts["report_period"].min(), last_period)
    joined["missing_common"] = joined["common_period"] & ~joined["matched"]
    stats = joined.groupby("stock_code").agg(panel_first=("asof", "min"), panel_last=("asof", "max"),
        panel_periods=("asof", "size"), matched_periods=("matched", "sum"),
        common_periods=("common_period", "sum"), missing_common_periods=("missing_common", "sum")).reset_index()
    source_stats = texts.groupby("stock_code").agg(source_name=("Coname", "last"),
        source_first=("report_period", "min"), source_last=("report_period", "max"),
        source_periods=("report_period", "size")).reset_index()
    stats = stats.merge(source_stats, on="stock_code", how="left", validate="1:1")
    stats["no_text_any_period"] = stats["source_periods"].isna()
    stats["missing_panel_periods"] = stats["panel_periods"] - stats["matched_periods"]
    stats["reason"] = "部分期间匹配或全部匹配"
    stats.loc[stats["matched_periods"].eq(0), "reason"] = "有历史文本但面板期间无同期文本"
    stats.loc[stats["common_periods"].eq(0), "reason"] = "面板记录全部晚于文本库末期"
    stats.loc[stats["no_text_any_period"] & stats["common_periods"].gt(0), "reason"] = "整个文本库无此代码"
    outputs = {
        "代码级文本覆盖.csv": stats,
        "整个文本库无文本的代码.csv": stats.loc[stats["no_text_any_period"]],
        "面板期间从未匹配文本的代码.csv": stats.loc[stats["matched_periods"].eq(0)],
        "共同期间缺文本的代码.csv": stats.loc[stats["missing_common_periods"].gt(0)],
        "共同期间缺文本的公司半年明细.csv": joined.loc[joined["missing_common"]],
    }
    # 用全量键集合独立复算匹配，不依赖之前生成的连接结果。
    keys = set(zip(texts["stock_code"], texts["report_period"]))
    expected = sum(key in keys for key in zip(panel["stock_code"], panel["asof"]))
    if expected != int(stats["matched_periods"].sum()) or len(panel) != len(joined):
        raise ValueError("匹配数量或连接行数核验失败")
    for name, frame in outputs.items():
        frame.to_csv(out / name, index=False, encoding="utf-8-sig")
    summary = dict(panel_codes=len(stats), no_text_any_period=int(stats["no_text_any_period"].sum()),
        never_matched_codes=int(stats["matched_periods"].eq(0).sum()),
        only_after_source_end=int(stats["common_periods"].eq(0).sum()),
        never_matched_in_common_period=int((stats["matched_periods"].eq(0) & stats["common_periods"].gt(0)).sum()),
        missing_common_codes=int(stats["missing_common_periods"].gt(0).sum()),
        missing_common_rows=int(stats["missing_common_periods"].sum()), matched_rows=expected)
    (out / "缺失代码核查汇总.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(stats.loc[stats["matched_periods"].eq(0) & stats["common_periods"].gt(0)].to_string(index=False))
    print("整个库无代码的面板首期分布：", stats.loc[stats["no_text_any_period"], "panel_first"].value_counts().to_dict())


if __name__ == "__main__":
    main()
