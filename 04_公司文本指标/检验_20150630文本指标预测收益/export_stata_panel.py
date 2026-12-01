#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出供 Stata 19.5 MP 直接读取的 2015—2025 股票文本面板（.dta），并标记金融行业。"""

from pathlib import Path
import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
TEXT_DIR = HERE.parent
ROOT = TEXT_DIR.parent
OUT_DIR = HERE / "结果"

MERGED_PANEL_PATH = TEXT_DIR / "stock_halfyear_with_text_metrics.parquet"
INDUSTRY_PATH = ROOT / "历史中间过程归档/01_核心构建流水线/面板数据整合/市场明细/上市公司行业分类.parquet"
DTA_OUT_PATH = OUT_DIR / "stock_text_panel_2015_2025.dta"


def attach_pit_industry(panel: pd.DataFrame) -> pd.DataFrame:
    """按 ImplementDate <= asof 匹配历史中上协/证监会行业分类（制造业取大类 Cxx，非制造业取门类）。"""
    ind_raw = pd.read_parquet(INDUSTRY_PATH, columns=["Symbol", "IndustryClassificationID", "ImplementDate", "IndustryCode"])
    ind_raw["stock_code"] = ind_raw["Symbol"].astype(str).str.strip().str.zfill(6)
    ind_raw["impl"] = pd.to_datetime(ind_raw["ImplementDate"], errors="coerce")

    def merge_std(base: pd.DataFrame, std_id: str, col_out: str) -> pd.DataFrame:
        sub = (
            ind_raw.loc[ind_raw["IndustryClassificationID"] == std_id, ["stock_code", "impl", "IndustryCode"]]
            .dropna(subset=["impl", "IndustryCode"])
            .sort_values(["impl", "stock_code"])
            .drop_duplicates(["stock_code", "impl"], keep="last")
        )
        matched = pd.merge_asof(
            base.sort_values("asof"),
            sub.sort_values("impl"),
            left_on="asof",
            right_on="impl",
            by="stock_code",
            direction="backward",
        )
        return matched.rename(columns={"IndustryCode": col_out}).drop(columns=["impl"])

    out = merge_std(panel, "P0221", "ind_capco")
    out = merge_std(out, "P0207", "ind_csrc2012")
    raw_code = out["ind_capco"].fillna(out["ind_csrc2012"]).astype("string")
    out["industry_std"] = np.where(raw_code.str.startswith("C", na=False), raw_code.str[:3], raw_code.str[:1])
    out["industry_std"] = pd.Series(out["industry_std"], index=out.index).replace({"nan": np.nan, "<NA>": np.nan, "": np.nan})
    out["is_financial"] = (out["industry_std"] == "J").astype(int)
    return out.sort_values(["stock_code", "date"]).reset_index(drop=True)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    df = pd.read_parquet(MERGED_PANEL_PATH)
    df = df.loc[df["mean_prob_score"].notna()].copy()
    df = attach_pit_industry(df)

    # 为离散指标生成未提及(U)置0版本，便于十项同时入模
    for i in range(1, 11):
        df[f"q{i}_score_fill0"] = df[f"q{i}_score"].fillna(0.0)

    # 构造 Stata 整型编码键：stock_id, period_id (1..22), ind_id, ind_time_id
    df["stock_id"] = pd.factorize(df["stock_code"])[0] + 1
    period_order = sorted(df["date"].unique())
    period_map = {dt: idx + 1 for idx, dt in enumerate(period_order)}
    df["period_id"] = df["date"].map(period_map).astype(int)
    df["ind_id"] = pd.factorize(df["industry_std"])[0] + 1
    df.loc[df["industry_std"].isna(), "ind_id"] = np.nan
    df["ind_time_id"] = pd.factorize(df["industry_std"].astype(str) + "_" + df["date"].astype(str))[0] + 1
    df.loc[df["industry_std"].isna(), "ind_time_id"] = np.nan

    keep_cols = [
        "stock_code", "stock_id", "date", "period_id", "industry_std", "ind_id", "ind_time_id", "is_financial",
        "ret6m_fwd", "size", "bm", "roa", "ret6m", "rec_change",
        "ep_ttm", "roe_ttm", "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio",
        "mean_prob_score", "mean_discrete_score",
        *[f"q{i}_prob_score" for i in range(1, 11)],
        *[f"q{i}_score" for i in range(1, 11)],
        *[f"q{i}_score_fill0" for i in range(1, 11)],
    ]
    export_df = df[keep_cols].copy()
    for col in export_df.columns:
        if col in ("stock_code", "industry_std"):
            export_df[col] = export_df[col].fillna("").astype(str)
        elif export_df[col].dtype == "object":
            export_df[col] = pd.to_numeric(export_df[col], errors="coerce")

    export_df.to_stata(DTA_OUT_PATH, write_index=False, version=118)
    n_fin = int(export_df["is_financial"].sum())
    print(f"已导出 Stata 数据集：{DTA_OUT_PATH.relative_to(ROOT)}（共 {len(export_df):,} 行，其中金融业 {n_fin:,} 行，非金融 {len(export_df)-n_fin:,} 行）")


if __name__ == "__main__":
    main()
