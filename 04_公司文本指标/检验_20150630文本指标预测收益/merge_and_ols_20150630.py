#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""合并公司文本20项指标至股票半年度面板，并检验 20150630 截面预测 2015H2 股票收益的 OLS 显著性。

功能说明：
1. 读取「01_股票基本面及行情/stock_halfyear.parquet」与「04_公司文本指标/面板汇总_全部年份.parquet」，
   剔除 2001 年 4 条试跑记录后，按 (stock_code, date) 左连接 10 项离散指标（q1_score..q10_score）、
   10 项连续概率指标（q1_prob_score..q10_prob_score）及汇总指标，保存为新 Parquet 文件（不修改原表）。
2. 在 date == 20150630 截面上，以 20150630-20151231 半年累计收益率（ret6m_fwd）为被解释变量：
   - 对全部 20 个单项指标 + 2 个综合均值指标逐一运行单变量 OLS 及 5 步递进加入控制变量的 OLS；
   - 运行 10 个连续概率指标联合放入同一方程的多元赛马（Horse-race）OLS；
   - 额外计算剔除 7-8 月财报披露期后的 2015年9-12月纯披露后收益（ret_2015_sep_dec）作无未来函数稳健性对照。
"""

from pathlib import Path
import numpy as np
import pandas as pd
import statsmodels.api as sm


HERE = Path(__file__).resolve().parent
TEXT_DIR = HERE.parent
ROOT = TEXT_DIR.parent
OUT_DIR = HERE / "结果"

STOCK_PANEL_PATH = ROOT / "01_股票基本面及行情/stock_halfyear.parquet"
MONTHLY_RET_PATH = ROOT / "01_股票基本面及行情/股票月度行情.parquet"
TEXT_PANEL_PATH = TEXT_DIR / "面板汇总_全部年份.parquet"
MERGED_PANEL_PATH = TEXT_DIR / "stock_halfyear_with_text_metrics.parquet"

ITEM_LABELS = {
    1: "订单储备",
    2: "产品销量",
    3: "销售单价",
    4: "采购成本",
    5: "新品放量",
    6: "客户与出海",
    7: "产能与投产",
    8: "库存状态",
    9: "客户回款",
    10: "下期预期",
}

DISCRETE_COLS = [f"q{i}_score" for i in range(1, 11)]
PROB_COLS = [f"q{i}_prob_score" for i in range(1, 11)]
SUMMARY_TEXT_COLS = ["disclosed_count", "sum_discrete_score", "mean_discrete_score", "sum_prob_score", "mean_prob_score"]

# 递进控制变量组：先加全覆盖市值/估值，再加盈利/过去收益，再加扩展财务特征，最后加覆盖面较窄的分析师评级变动
CONTROL_SPECS = [
    ("M0_单变量", []),
    ("M1_+规模与账面市值比", ["size", "bm"]),
    ("M2_+盈利与过去半年收益", ["size", "bm", "roa", "ret6m"]),
    (
        "M3_+扩展基本面与流通盘",
        ["size", "bm", "roa", "ret6m", "ep_ttm", "roe_ttm", "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio"],
    ),
    ("M4_基准五控制(含评级变动)", ["size", "bm", "roa", "ret6m", "rec_change"]),
    (
        "M5_全控制变量",
        ["size", "bm", "roa", "ret6m", "rec_change", "ep_ttm", "roe_ttm", "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio"],
    ),
]


def build_merged_panel() -> pd.DataFrame:
    """按报告期 (stock_code, date) 将 20 项文本指标并入股票半年度面板，写出新文件。"""
    stock_df = pd.read_parquet(STOCK_PANEL_PATH)
    text_df = pd.read_parquet(TEXT_PANEL_PATH)

    # 剔除 2001 年 4 条测试残留记录，统一主键类型
    text_df = text_df.loc[text_df["file_year"] >= 2015].copy()
    text_df["date"] = text_df["date"].astype(int)

    if text_df.duplicated(["stock_code", "date"]).any():
        raise ValueError("文本指标表在 (stock_code, date) 上存在重复记录")

    keep_text_cols = [
        "stock_code",
        "date",
        "report_period",
        "report_type",
        "truncated",
        *SUMMARY_TEXT_COLS,
        *DISCRETE_COLS,
        *PROB_COLS,
    ]
    merged = stock_df.merge(
        text_df[keep_text_cols],
        on=["stock_code", "date"],
        how="left",
        validate="1:1",
    )
    merged.to_parquet(MERGED_PANEL_PATH, index=False)
    return merged


def compute_post_disclosure_return_2015() -> pd.DataFrame:
    """计算 2015年9月—12月（半年报法定披露截止日 8月31日 之后）的 4 个月累计股票收益率。"""
    monthly = pd.read_parquet(MONTHLY_RET_PATH, columns=["stock_code", "month", "Mretwd"])
    window = monthly.loc[(monthly["month"] >= "2015-09-01") & (monthly["month"] <= "2015-12-31")].copy()
    window["gross_ret"] = 1.0 + window["Mretwd"]
    agg = (
        window.groupby("stock_code", as_index=False)
        .agg(valid_months=("Mretwd", "count"), gross_prod=("gross_ret", "prod"))
    )
    agg["ret_2015_sep_dec"] = (agg["gross_prod"] - 1.0).where(agg["valid_months"] == 4)
    return agg[["stock_code", "ret_2015_sep_dec"]]


def fit_single_indicator_ols(df: pd.DataFrame, y_col: str, x_col: str, controls: list[str]) -> dict:
    """运行单个文本指标 + 指定控制变量的普通最小二乘回归（同时报告经典标准误与 HC1 异方差稳健标准误）。"""
    needed = [y_col, x_col, *controls]
    sample = df[needed].dropna()
    n_obs = len(sample)
    if n_obs <= len(controls) + 5:
        return {
            "N": n_obs,
            "coef": np.nan,
            "se_ols": np.nan,
            "t_ols": np.nan,
            "p_ols": np.nan,
            "t_hc1": np.nan,
            "p_hc1": np.nan,
            "r2": np.nan,
        }

    design = sm.add_constant(sample[[x_col, *controls]].astype(float), has_constant="add")
    target = sample[y_col].astype(float)
    res_ols = sm.OLS(target, design).fit()
    res_hc1 = sm.OLS(target, design).fit(cov_type="HC1")
    return {
        "N": n_obs,
        "coef": float(res_ols.params[x_col]),
        "se_ols": float(res_ols.bse[x_col]),
        "t_ols": float(res_ols.tvalues[x_col]),
        "p_ols": float(res_ols.pvalues[x_col]),
        "t_hc1": float(res_hc1.tvalues[x_col]),
        "p_hc1": float(res_hc1.pvalues[x_col]),
        "r2": float(res_ols.rsquared),
    }


def run_stepwise_evaluations(cs_2015: pd.DataFrame) -> pd.DataFrame:
    """对 10 个离散指标、10 个连续指标及 2 个综合均值指标执行逐步回归。"""
    indicators = []
    for idx in range(1, 11):
        indicators.append((f"q{idx}_score", "离散(-1/0/+1)", idx, ITEM_LABELS[idx]))
    indicators.append(("mean_discrete_score", "离散综合均值", 0, "十项已披露离散均值"))

    for idx in range(1, 11):
        indicators.append((f"q{idx}_prob_score", "连续概率P(P)-P(N)", idx, ITEM_LABELS[idx]))
    indicators.append(("mean_prob_score", "连续综合均值", 0, "十项连续概率分均值"))

    records = []
    for col_name, metric_type, item_id, item_label in indicators:
        row_info = {
            "indicator": col_name,
            "metric_type": metric_type,
            "item_id": item_id,
            "item_label": item_label,
        }
        for spec_name, ctrl_cols in CONTROL_SPECS:
            stats = fit_single_indicator_ols(cs_2015, "ret6m_fwd", col_name, ctrl_cols)
            for key, val in stats.items():
                row_info[f"{spec_name}_{key}"] = val

        # 附加：严格披露后（2015年9-12月）控制规模/BM/ROA/过去半年收益的对照结果
        pit_stats = fit_single_indicator_ols(cs_2015, "ret_2015_sep_dec", col_name, ["size", "bm", "roa", "ret6m"])
        for key, val in pit_stats.items():
            row_info[f"PIT_9至12月_M2_{key}"] = val

        records.append(row_info)

    return pd.DataFrame(records)


def run_joint_horse_race(cs_2015: pd.DataFrame) -> pd.DataFrame:
    """将全部 10 个连续概率指标同时放入同一多元 OLS 回归，检验各自独立增量解释力。"""
    records = []
    for spec_name, ctrl_cols in CONTROL_SPECS:
        needed = ["ret6m_fwd", *PROB_COLS, *ctrl_cols]
        sample = cs_2015[needed].dropna()
        design = sm.add_constant(sample[[*PROB_COLS, *ctrl_cols]].astype(float), has_constant="add")
        target = sample["ret6m_fwd"].astype(float)
        res_ols = sm.OLS(target, design).fit()
        res_hc1 = sm.OLS(target, design).fit(cov_type="HC1")

        for idx in range(1, 11):
            col = f"q{idx}_prob_score"
            records.append(
                {
                    "model": spec_name,
                    "N": len(sample),
                    "model_r2": float(res_ols.rsquared),
                    "model_adj_r2": float(res_ols.rsquared_adj),
                    "indicator": col,
                    "item_label": ITEM_LABELS[idx],
                    "coef": float(res_ols.params[col]),
                    "t_ols": float(res_ols.tvalues[col]),
                    "p_ols": float(res_ols.pvalues[col]),
                    "t_hc1": float(res_hc1.tvalues[col]),
                    "p_hc1": float(res_hc1.pvalues[col]),
                }
            )
    return pd.DataFrame(records)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    merged = build_merged_panel()
    post_ret = compute_post_disclosure_return_2015()

    cs_2015 = merged.loc[merged["date"] == 20150630].merge(post_ret, on="stock_code", how="left", validate="1:1")

    total_stocks = len(cs_2015)
    matched_text = int(cs_2015["mean_prob_score"].notna().sum())
    usable_reg = int((cs_2015["mean_prob_score"].notna() & cs_2015["ret6m_fwd"].notna()).sum())
    all10_discrete = int((cs_2015[DISCRETE_COLS].notna().all(axis=1) & cs_2015["ret6m_fwd"].notna()).sum())

    print(f"已生成合并面板：{MERGED_PANEL_PATH.relative_to(ROOT)}（共 {len(merged):,} 行）")
    print(
        f"20150630 截面：A股总数 {total_stocks}，匹配到文本指标 {matched_text}，"
        f"且具完整 2015H2 收益率 {usable_reg}（10项离散分同时非空仅 {all10_discrete} 家）。"
    )

    stepwise_df = run_stepwise_evaluations(cs_2015)
    joint_df = run_joint_horse_race(cs_2015)

    stepwise_path = OUT_DIR / "单变量与逐步控制变量OLS汇总_20150630.csv"
    joint_path = OUT_DIR / "十项连续指标联合多元OLS汇总_20150630.csv"
    stepwise_df.to_csv(stepwise_path, index=False, encoding="utf-8-sig")
    joint_df.to_csv(joint_path, index=False, encoding="utf-8-sig")
    print(f"逐步回归结果已保存：{stepwise_path.relative_to(ROOT)}")
    print(f"联合多元回归结果已保存：{joint_path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
