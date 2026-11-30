"""独立核验整理结果：唯一键、全文完整性、连接覆盖和原文件保留。"""
from pathlib import Path
import hashlib
import json
import sys

import pandas as pd


def require(ok, message):
    if not ok:
        raise ValueError(message)


def main():
    out = Path(sys.argv[1])
    base = Path(__file__).resolve().parents[2]
    index = pd.read_csv(out / "text_index.csv", dtype={"stock_code": str, "date": str})
    require(not index.duplicated(["stock_code", "report_period"]).any(), "文本键不唯一")
    rows, sampled = 0, 0
    for path in sorted((out / "text_corpus").glob("*.parquet")):
        data = pd.read_parquet(path)
        rows += len(data)
        require(data["text"].str.len().equals(data["text_chars"]), f"正文长度错误：{path}")
        samples = pd.concat([data.sample(min(5, len(data)), random_state=20261111), data.loc[data["encoding_review"]]]).drop_duplicates("source_path")
        for _, row in samples.iterrows():
            raw = (base / row["source_path"]).read_bytes()
            require(hashlib.sha256(raw).hexdigest() == row["sha256"], "原文件哈希不一致")
            require(raw.decode(row["encoding"]) == row["text"], "正文与原始文件不一致")
            sampled += 1
    require(rows == len(index), "正文与索引行数不同")
    panel_path = base / "股票与上市公司_基本面数据/股票半年度面板/结果/stock_halfyear.csv"
    panel = pd.read_csv(panel_path, usecols=["stock_code", "asof"], dtype=str)
    panel["stock_code"] = panel["stock_code"].str.zfill(6)
    joined = pd.read_csv(out / "stock_text_same_period.csv", dtype={"stock_code": str})
    require(panel.equals(joined[["stock_code", "asof"]]), "连接改变了股票面板行数或顺序")
    keys = set(zip(index.loc[index["text_present"], "stock_code"], index.loc[index["text_present"], "report_period"]))
    expected = [key in keys for key in zip(panel["stock_code"], panel["asof"])]
    require(expected == joined["has_text_same_period"].tolist(), "匹配标记不正确")
    require(index["publication_date"].isna().all(), "未知披露日被填充")
    summary = json.loads((out / "summary.json").read_text())
    require(hashlib.sha256(panel_path.read_bytes()).hexdigest() == summary["panel_sha256"], "原始股票面板发生变化")
    result = {"passed": True, "parquet_rows": rows, "source_text_samples": sampled,
              "panel_rows_verified": len(panel), "matching_flags_verified": len(expected)}
    (out / "verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(result)


if __name__ == "__main__":
    main()
