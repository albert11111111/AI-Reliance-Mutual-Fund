"""整理本地管理层讨论文本，并核对股票半年度面板；不改写原始文件。"""
from pathlib import Path
from datetime import datetime
import hashlib
import json
import re

import pandas as pd

BASE = Path(__file__).resolve().parents[2]
SOURCE = BASE / "公司文本数据/CMDA_管理层讨论与分析_ALL"
PANEL = BASE / "股票与上市公司_基本面数据/股票半年度面板/结果/stock_halfyear.csv"
KEY = ["stock_code", "report_period"]


def csv(frame, path):
    frame.to_csv(path, index=False, encoding="utf-8-sig")


def main():
    # 每次运行另建目录，防止覆盖此前结果；原始编码和全文不做清洗。
    out = Path(__file__).parent / "结果" / datetime.now().strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True)
    corpus = out / "text_corpus"
    corpus.mkdir()
    indices, invalid, headers, sources = [], [], [], []
    for folder in sorted(p for p in SOURCE.iterdir() if p.is_dir() and p.name.isdigit()):
        workbook = folder / f"管理层讨论与分析_{folder.name}.xlsx"
        meta = pd.read_excel(workbook, dtype=str)
        sources.append({"path": str(workbook.relative_to(BASE)), "sha256": hashlib.sha256(workbook.read_bytes()).hexdigest()})
        # 部分年度含中文说明行，仅按明确的股票代码字段识别，保留剔除记录。
        valid_code = meta["Scode"].str.fullmatch(r"\d{6}", na=False)
        headers.append(meta.loc[~valid_code].assign(source_workbook=str(workbook.relative_to(BASE))))
        meta = meta.loc[valid_code].rename(columns={"Scode": "stock_code", "Anatime": "report_period"})
        meta["source_workbook"] = str(workbook.relative_to(BASE))
        if meta.duplicated(KEY).any():
            csv(meta.loc[meta.duplicated(KEY, keep=False)], out / "重复元数据.csv")
            raise ValueError("元数据存在重复公司报告期，已保存明细，不能擅自选取版本")
        records = []
        for file in sorted((folder / "文本").glob("*.txt")):
            match = re.fullmatch(r"(\d{6})_(\d{4}-\d{2}-\d{2})\.txt", file.name)
            if not match:
                invalid.append({"source_path": str(file.relative_to(BASE)), "issue": "文件名无法解析"})
                continue
            raw = file.read_bytes()
            try:
                text = raw.decode("utf-8-sig")
                error, encoding = False, "utf-8-sig"
            except UnicodeDecodeError:
                # 已核验的混合编码文件：严格解码并保留编码标记，禁止替换坏字符。
                try:
                    text = raw.decode("gb18030")
                    error, encoding = False, "gb18030"
                except UnicodeDecodeError:
                    text, error, encoding = None, True, "unknown"
            records.append(dict(stock_code=match[1], report_period=match[2],
                source_path=str(file.relative_to(BASE)), text=text, decode_error=error,
                encoding=encoding, encoding_review=encoding != "utf-8-sig",
                file_bytes=len(raw), text_chars=len(text) if text is not None else None,
                sha256=hashlib.sha256(raw).hexdigest()))
        docs = pd.DataFrame(records)
        if docs.duplicated(KEY).any():
            raise ValueError(f"{folder.name} 文本公司报告期重复")
        joined = meta.merge(docs, on=KEY, how="outer", validate="1:1", indicator="source_match")
        joined["source_match"] = joined["source_match"].astype(str)
        dates = pd.to_datetime(joined["report_period"], errors="coerce")
        joined["valid_halfyear"] = dates.dt.strftime("%m-%d").isin(["06-30", "12-31"])
        joined["year_consistent"] = dates.dt.year.astype("Int64").astype(str).eq(folder.name) & joined["Year"].eq(folder.name)
        joined["date"] = dates.dt.strftime("%Y%m%d")
        joined["report_type"] = dates.dt.month.map({6: "半年报", 12: "年报"})
        joined["text_present"] = joined["text"].fillna("").str.strip().ne("")
        # 日期仅为报告期候选，绝不把半年末或文件修改日期当成公开可得日期。
        joined["publication_date"] = None
        joined["pit_status"] = "unverified_publication_and_version"
        joined["formal_sample_period"] = dates.between("2010-01-01", "2026-06-30")
        joined["parquet_path"] = f"text_corpus/{folder.name}.parquet"
        joined.to_parquet(corpus / f"{folder.name}.parquet", index=False, compression="zstd")
        indices.append(joined.drop(columns="text"))
        print(f"{folder.name}: {len(meta)} metadata, {len(docs)} texts", flush=True)
    index = pd.concat(indices, ignore_index=True)
    csv(pd.concat(headers, ignore_index=True), out / "剔除的表头或无效代码行.csv")
    csv(pd.DataFrame(invalid, columns=["source_path", "issue"]), out / "文件名异常.csv")
    if index.duplicated(KEY).any():
        csv(index.loc[index.duplicated(KEY, keep=False)], out / "跨年重复键.csv")
        raise ValueError("存在跨年重复键，请核查来源")
    index["repeated_content"] = index["sha256"].notna() & index["sha256"].duplicated(keep=False)
    csv(index, out / "text_index.csv")
    csv(index.loc[index["repeated_content"]], out / "重复正文核查.csv")
    issues = (~index["valid_halfyear"] | ~index["year_consistent"] | ~index["text_present"] |
              index["source_match"].ne("both") | index["decode_error"].eq(True) | index["encoding_review"].eq(True))
    csv(index.loc[issues], out / "来源与文本异常.csv")
    panel = pd.read_csv(PANEL, usecols=["stock_code", "asof", "date"], dtype=str)
    panel["stock_code"] = panel["stock_code"].str.zfill(6)
    if panel.duplicated(["stock_code", "asof"]).any():
        raise ValueError("股票面板的股票代码与时点不唯一")
    # 这是同期覆盖核验，不能作为投资时点的可用信息连接。
    matched = panel.merge(index.drop(columns="date"), left_on=["stock_code", "asof"],
                          right_on=KEY, how="left", validate="1:1")
    matched["has_text_same_period"] = matched["text_present"].eq(True)
    csv(matched, out / "stock_text_same_period.csv")
    csv(matched.loc[~matched["has_text_same_period"]], out / "股票面板缺文本.csv")
    coverage = matched.groupby("asof").agg(panel_rows=("stock_code", "size"), matched_texts=("has_text_same_period", "sum"))
    coverage["coverage"] = coverage["matched_texts"] / coverage["panel_rows"]
    csv(coverage.reset_index(), out / "分半年度覆盖率.csv")
    reverse = index.merge(panel[["stock_code", "asof"]], left_on=KEY,
                          right_on=["stock_code", "asof"], how="left", validate="1:1")
    unmatched = reverse.loc[reverse["asof"].isna()].copy()
    unmatched["reason"] = "同公司同报告期不在面板"
    unmatched.loc[~unmatched["stock_code"].isin(panel["stock_code"]), "reason"] = "股票代码不在面板"
    unmatched.loc[~unmatched["report_period"].between(panel["asof"].min(), panel["asof"].max()), "reason"] = "报告期在面板区间外"
    csv(unmatched, out / "文本未匹配股票面板.csv")
    bridge_path = PANEL.parent / "stock_code_bridge.csv"
    bridge = pd.read_csv(bridge_path, dtype=str)
    candidates = unmatched.merge(bridge.loc[bridge["holding_code"].ne(bridge["stock_code"])],
        left_on="stock_code", right_on="holding_code", how="inner", suffixes=("_text", "_candidate"))
    # 代码桥是既有静态映射，只供核查，不自动回填历史公司身份。
    csv(candidates, out / "代码变更候选.csv")
    summary = dict(text_records=len(index), text_companies=index["stock_code"].nunique(),
        text_period_min=index["report_period"].min(), text_period_max=index["report_period"].max(),
        panel_rows=len(panel), panel_companies=panel["stock_code"].nunique(),
        panel_start=panel["asof"].min(), panel_end=panel["asof"].max(),
        matched=int(matched["has_text_same_period"].sum()),
        coverage=float(matched["has_text_same_period"].mean()),
        source_issues=int(issues.sum()), duplicate_content_rows=int(index["repeated_content"].sum()),
        invalid_filenames=len(invalid), removed_header_rows=sum(len(d) for d in headers),
        unmatched_text_reasons=unmatched["reason"].value_counts().to_dict(),
        code_change_candidate_rows=len(candidates),
        source_bytes=int(index["file_bytes"].sum()),
        parquet_bytes=sum(p.stat().st_size for p in corpus.glob("*.parquet")),
        panel_sha256=hashlib.sha256(PANEL.read_bytes()).hexdigest(), source_workbooks=sources)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "source_workbooks"}, ensure_ascii=False, indent=2))
    print(out)


if __name__ == "__main__":
    main()
