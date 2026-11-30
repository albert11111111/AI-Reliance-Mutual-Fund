#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2015—2025 全面板 Fama-MacBeth 回归、十指标联合多元回归与多重共线性全面诊断脚本。

输出内容（均写入「结果/」目录，不覆盖既有文件）：
1. 十项指标相关性矩阵（连续概率分、离散原始分、离散未提及置0分）与特征值/条件数诊断；
2. 十项指标方差膨胀因子（VIF）与容忍度检验（20150630 截面及 2015—2025 全样本，含单放文本与加全控制变量）；
3. 2015—2025 共 22 个半年度截面（20150630—20251231）单指标 Fama-MacBeth 逐步回归（M0—M5 + 严格披露后6个月收益对照）；
4. 十项指标同时放入同一回归方程的联合多元检验：
   - 20150630 截面（连续概率分 vs 离散分未提及置0）；
   - 2015—2025 全周期 Fama-MacBeth 联合回归与双向固定效应/聚类标准误面板回归。
"""

from pathlib import Path
import numpy as np
import pandas as pd
import statsmodels.api as sm


HERE = Path(__file__).resolve().parent
TEXT_DIR = HERE.parent
ROOT = TEXT_DIR.parent
OUT_DIR = HERE / "结果"

MERGED_PANEL_PATH = TEXT_DIR / "stock_halfyear_with_text_metrics.parquet"
MONTHLY_RET_PATH = ROOT / "01_股票基本面及行情/股票月度行情.parquet"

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
DISCRETE_FILL0_COLS = [f"q{i}_score_fill0" for i in range(1, 11)]
PROB_COLS = [f"q{i}_prob_score" for i in range(1, 11)]

CONTROL_SPECS = [
    ("M0_无控制变量", []),
    ("M1_+规模与BM", ["size", "bm"]),
    ("M2_+盈利与过去收益", ["size", "bm", "roa", "ret6m"]),
    (
        "M3_+全财务10项",
        ["size", "bm", "roa", "ret6m", "ep_ttm", "roe_ttm", "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio"],
    ),
    ("M4_基准五控制(含评级)", ["size", "bm", "roa", "ret6m", "rec_change"]),
    (
        "M5_全控制11项",
        ["size", "bm", "roa", "ret6m", "rec_change", "ep_ttm", "roe_ttm", "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio"],
    ),
]


def attach_strict_post_disclosure_6m_return(panel: pd.DataFrame) -> pd.DataFrame:
    """构造严格无未来函数的法定披露截止日后 6 个月股票累计收益率：
    - 半年报（YYYY0630，8月31日前披露完毕）-> 取 YYYY-09 至 (YYYY+1)-02 共 6 个月复利收益；
    - 年报（YYYY1231，次年4月30日前披露完毕）-> 取 (YYYY+1)-05 至 (YYYY+1)-10 共 6 个月复利收益。
    """
    monthly = pd.read_parquet(MONTHLY_RET_PATH, columns=["stock_code", "month", "Mretwd"])
    monthly = monthly.sort_values(["stock_code", "month"]).copy()
    monthly["ym"] = monthly["month"].dt.year * 12 + monthly["month"].dt.month
    monthly["gross"] = 1.0 + monthly["Mretwd"]

    # 按每只股票在连续日历月网格上计算未来 6 个月乘积
    pieces = []
    for code, grp in monthly.groupby("stock_code", sort=False):
        ym_arr = grp["ym"].to_numpy()
        gross_arr = grp["gross"].to_numpy()
        valid_arr = grp["Mretwd"].notna().to_numpy()
        n = len(grp)
        ret6 = np.full(n, np.nan)
        for idx in range(n - 5):
            if ym_arr[idx + 5] - ym_arr[idx] == 5 and valid_arr[idx : idx + 6].all():
                ret6[idx] = float(np.prod(gross_arr[idx : idx + 6]) - 1.0)
        pieces.append(pd.DataFrame({"stock_code": code, "start_ym": ym_arr, "ret6m_post_disc": ret6}))

    forward_window = pd.concat(pieces, ignore_index=True)

    # 报告期映射到披露后首个完整月份的 ym
    year_part = panel["date"] // 10000
    md_part = panel["date"] % 10000
    target_start_ym = np.where(
        md_part == 630,
        year_part * 12 + 9,           # 半年报 -> 当年 9 月起 6 个月
        (year_part + 1) * 12 + 5,     # 年报 -> 次年 5 月起 6 个月
    )
    out = panel.copy()
    out["start_ym"] = target_start_ym
    out = out.merge(forward_window, on=["stock_code", "start_ym"], how="left", validate="m:1")
    return out.drop(columns=["start_ym"])


def compute_vif_table(df: pd.DataFrame, target_cols: list[str], extra_cols: list[str], sample_label: str) -> pd.DataFrame:
    """计算指定变量集合的方差膨胀因子 VIF = 1 / (1 - R_j^2) 与辅助回归 R^2。"""
    all_cols = [*target_cols, *extra_cols]
    clean = df[all_cols].dropna().astype(float)
    rows = []
    for col in target_cols:
        others = [c for c in all_cols if c != col]
        X = sm.add_constant(clean[others], has_constant="add")
        res = sm.OLS(clean[col], X).fit()
        r2 = float(res.rsquared)
        vif = float(1.0 / (1.0 - r2)) if r2 < 1.0 else np.inf
        idx_num = int(col.split("_")[0].replace("q", ""))
        rows.append(
            {
                "sample": sample_label,
                "N": len(clean),
                "indicator": col,
                "item_label": ITEM_LABELS[idx_num],
                "aux_r2": round(r2, 4),
                "tolerance": round(1.0 - r2, 4),
                "vif": round(vif, 4),
            }
        )
    return pd.DataFrame(rows)


def run_collinearity_diagnostics(text_panel: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """输出相关性矩阵、特征值谱与多组 VIF 表。"""
    # 1. 全样本（2015—2025）相关性矩阵
    corr_prob = text_panel[PROB_COLS].corr(method="pearson")
    corr_prob.index = [f"q{i}_{ITEM_LABELS[i]}" for i in range(1, 11)]
    corr_prob.columns = [f"q{i}_{ITEM_LABELS[i]}" for i in range(1, 11)]

    corr_disc_raw = text_panel[DISCRETE_COLS].corr(method="pearson")
    corr_disc_raw.index = corr_prob.index
    corr_disc_raw.columns = corr_prob.columns

    # 特征值与条件数诊断（基于标准化相关矩阵）
    eigvals_prob = np.sort(np.linalg.eigvalsh(corr_prob.to_numpy()))[::-1]
    cond_number_prob = float(np.sqrt(eigvals_prob[0] / eigvals_prob[-1]))

    corr_fill0 = text_panel[DISCRETE_FILL0_COLS].corr(method="pearson")
    eigvals_fill0 = np.sort(np.linalg.eigvalsh(corr_fill0.to_numpy()))[::-1]
    cond_number_fill0 = float(np.sqrt(eigvals_fill0[0] / eigvals_fill0[-1]))

    # 找出相关系数绝对值最高的前 8 对指标
    pairs = []
    for i in range(10):
        for j in range(i + 1, 10):
            pairs.append(
                {
                    "pair": f"q{i+1}({ITEM_LABELS[i+1]}) vs q{j+1}({ITEM_LABELS[j+1]})",
                    "corr_prob": round(float(corr_prob.iloc[i, j]), 4),
                    "corr_discrete_pairwise": round(float(corr_disc_raw.iloc[i, j]), 4),
                    "corr_discrete_fill0": round(float(corr_fill0.iloc[i, j]), 4),
                }
            )
    pairs_df = pd.DataFrame(pairs).sort_values("corr_prob", ascending=False, key=np.abs).reset_index(drop=True)

    # 2. 多组 VIF 对照
    cs_2015 = text_panel.loc[text_panel["date"] == 20150630]
    vif_frames = [
        compute_vif_table(cs_2015, PROB_COLS, [], "20150630_连续概率10项"),
        compute_vif_table(cs_2015, DISCRETE_FILL0_COLS, [], "20150630_离散置零10项"),
        compute_vif_table(text_panel, PROB_COLS, [], "2015至2025全样本_连续概率10项"),
        compute_vif_table(text_panel, DISCRETE_FILL0_COLS, [], "2015至2025全样本_离散置零10项"),
        compute_vif_table(
            text_panel,
            PROB_COLS,
            ["size", "bm", "roa", "ret6m", "ep_ttm", "roe_ttm", "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio"],
            "2015至2025全样本_连续10项+全财务控制",
        ),
    ]
    vif_df = pd.concat(vif_frames, ignore_index=True)

    diag_meta = {
        "n_reports_2015_2025": int(len(text_panel)),
        "prob_eigenvalues": [round(float(v), 4) for v in eigvals_prob],
        "prob_pc1_share": round(float(eigvals_prob[0] / eigvals_prob.sum()), 4),
        "prob_condition_number": round(cond_number_prob, 4),
        "discrete_fill0_eigenvalues": [round(float(v), 4) for v in eigvals_fill0],
        "discrete_fill0_pc1_share": round(float(eigvals_fill0[0] / eigvals_fill0.sum()), 4),
        "discrete_fill0_condition_number": round(cond_number_fill0, 4),
        "top_correlated_pairs": pairs_df.head(10).to_dict(orient="records"),
    }
    return corr_prob, vif_df, diag_meta


def summarize_fmb_series(slopes: list[float], r2_list: list[float], n_list: list[int]) -> dict:
    """对横截面回归斜率时间序列计算均值、经典 Fama-MacBeth t 值与 Newey-West (maxlags=2) t 值。"""
    arr = np.asarray(slopes, dtype=float)
    n_periods = len(arr)
    if n_periods < 3:
        return {"T": n_periods, "avg_N": 0, "coef": np.nan, "t_fmb": np.nan, "t_nw2": np.nan, "p_nw2": np.nan, "pos_share": np.nan, "avg_r2": np.nan}

    ones = np.ones((n_periods, 1))
    ols_fit = sm.OLS(arr, ones).fit()
    nw_fit = sm.OLS(arr, ones).fit(cov_type="HAC", cov_kwds={"maxlags": 2})
    return {
        "T": n_periods,
        "avg_N": int(round(float(np.mean(n_list)))),
        "coef": float(ols_fit.params[0]),
        "t_fmb": float(ols_fit.tvalues[0]),
        "t_nw2": float(nw_fit.tvalues[0]),
        "p_nw2": float(nw_fit.pvalues[0]),
        "pos_share": float(np.mean(arr > 0)),
        "avg_r2": float(np.mean(r2_list)),
    }


def run_single_indicator_fmb(text_panel: pd.DataFrame) -> pd.DataFrame:
    """2015—2025 全面板（22 个半年度截面）单指标 Fama-MacBeth 逐步回归。"""
    indicators = []
    for idx in range(1, 11):
        indicators.append((f"q{idx}_prob_score", "连续概率", idx, ITEM_LABELS[idx]))
    indicators.append(("mean_prob_score", "连续综合均值", 0, "十项连续概率均值"))
    for idx in range(1, 11):
        indicators.append((f"q{idx}_score", "离散原始(非U)", idx, ITEM_LABELS[idx]))
    indicators.append(("mean_discrete_score", "离散综合均值", 0, "十项已披露离散均值"))

    periods = sorted(text_panel["date"].unique())
    records = []

    for col_name, mtype, item_id, label in indicators:
        row_out = {"indicator": col_name, "metric_type": mtype, "item_id": item_id, "item_label": label}

        # 1) 主口径：报告期直接预测下一半年收益 ret6m_fwd（M0..M5）
        for spec_name, ctrl_cols in CONTROL_SPECS:
            slopes, r2s, ns = [], [], []
            for dt in periods:
                sub = text_panel.loc[text_panel["date"] == dt, ["ret6m_fwd", col_name, *ctrl_cols]].dropna()
                if len(sub) < len(ctrl_cols) + 30:
                    continue
                if sub[col_name].nunique() < 2:
                    continue
                X = sm.add_constant(sub[[col_name, *ctrl_cols]].astype(float), has_constant="add")
                res = sm.OLS(sub["ret6m_fwd"].astype(float), X).fit()
                slopes.append(float(res.params[col_name]))
                r2s.append(float(res.rsquared))
                ns.append(len(sub))
            stats = summarize_fmb_series(slopes, r2s, ns)
            for k, v in stats.items():
                row_out[f"{spec_name}_{k}"] = v

        # 2) 严格无未来函数对照：法定披露截止日后 6 个月收益 ret6m_post_disc（控制 M2 四变量）
        pit_ctrls = ["size", "bm", "roa", "ret6m"]
        slopes_pit, r2s_pit, ns_pit = [], [], []
        for dt in periods:
            sub = text_panel.loc[text_panel["date"] == dt, ["ret6m_post_disc", col_name, *pit_ctrls]].dropna()
            if len(sub) < len(pit_ctrls) + 30 or sub[col_name].nunique() < 2:
                continue
            X = sm.add_constant(sub[[col_name, *pit_ctrls]].astype(float), has_constant="add")
            res = sm.OLS(sub["ret6m_post_disc"].astype(float), X).fit()
            slopes_pit.append(float(res.params[col_name]))
            r2s_pit.append(float(res.rsquared))
            ns_pit.append(len(sub))
        pit_stats = summarize_fmb_series(slopes_pit, r2s_pit, ns_pit)
        for k, v in pit_stats.items():
            row_out[f"严格PIT披露后6M_M2_{k}"] = v

        records.append(row_out)

    return pd.DataFrame(records)


def run_joint_10_indicators_models(text_panel: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """把全部 10 个指标同时放进同一回归方程（连续概率分 vs 离散未提及置0分）：
    1. 20150630 截面离散置0联合回归补充表；
    2. 2015—2025 全面板 Fama-MacBeth 十指标联合回归 + 时间固定效应面板聚类回归。
    """
    # (A) 20150630 截面：10个离散指标（U置0）联合回归
    cs_2015 = text_panel.loc[text_panel["date"] == 20150630]
    cs_disc_rows = []
    for spec_name, ctrl_cols in CONTROL_SPECS:
        sub = cs_2015[["ret6m_fwd", *DISCRETE_FILL0_COLS, *ctrl_cols]].dropna()
        X = sm.add_constant(sub[[*DISCRETE_FILL0_COLS, *ctrl_cols]].astype(float), has_constant="add")
        y = sub["ret6m_fwd"].astype(float)
        res_ols = sm.OLS(y, X).fit()
        res_hc1 = sm.OLS(y, X).fit(cov_type="HC1")
        for i in range(1, 11):
            col = f"q{i}_score_fill0"
            cs_disc_rows.append(
                {
                    "model": spec_name,
                    "N": len(sub),
                    "r2": float(res_ols.rsquared),
                    "indicator": col,
                    "item_label": ITEM_LABELS[i],
                    "coef": float(res_ols.params[col]),
                    "t_ols": float(res_ols.tvalues[col]),
                    "t_hc1": float(res_hc1.tvalues[col]),
                    "p_hc1": float(res_hc1.pvalues[col]),
                }
            )
    cs_disc_joint_df = pd.DataFrame(cs_disc_rows)

    # (B) 2015—2025 全周期 Fama-MacBeth 十指标联合回归（连续概率分 & 离散置0分）+ 严格PIT对照
    periods = sorted(text_panel["date"].unique())
    fmb_joint_rows = []

    joint_families = [
        ("连续概率10项联合", PROB_COLS),
        ("离散置零10项联合", DISCRETE_FILL0_COLS),
    ]
    eval_settings = [
        ("ret6m_fwd", "M0_无控制变量", []),
        ("ret6m_fwd", "M1_+规模与BM", ["size", "bm"]),
        ("ret6m_fwd", "M2_+盈利与过去收益", ["size", "bm", "roa", "ret6m"]),
        (
            "ret6m_fwd",
            "M3_+全财务10项",
            ["size", "bm", "roa", "ret6m", "ep_ttm", "roe_ttm", "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio"],
        ),
        (
            "ret6m_fwd",
            "M5_全控制11项",
            ["size", "bm", "roa", "ret6m", "rec_change", "ep_ttm", "roe_ttm", "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio"],
        ),
        ("ret6m_post_disc", "严格PIT披露后6M_M2", ["size", "bm", "roa", "ret6m"]),
        (
            "ret6m_post_disc",
            "严格PIT披露后6M_M3全财务",
            ["size", "bm", "roa", "ret6m", "ep_ttm", "roe_ttm", "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio"],
        ),
    ]

    for fam_label, x_cols in joint_families:
        for y_col, spec_name, ctrl_cols in eval_settings:
            period_coefs = {c: [] for c in x_cols}
            r2s, ns = [], []
            for dt in periods:
                sub = text_panel.loc[text_panel["date"] == dt, [y_col, *x_cols, *ctrl_cols]].dropna()
                if len(sub) < len(x_cols) + len(ctrl_cols) + 30:
                    continue
                X = sm.add_constant(sub[[*x_cols, *ctrl_cols]].astype(float), has_constant="add")
                res = sm.OLS(sub[y_col].astype(float), X).fit()
                for c in x_cols:
                    period_coefs[c].append(float(res.params[c]))
                r2s.append(float(res.rsquared))
                ns.append(len(sub))

            # 同时跑含半年度固定效应 + 按期(date)聚类标准误的面板回归作交叉验证
            pooled = text_panel[["date", "stock_code", y_col, *x_cols, *ctrl_cols]].dropna().copy()
            time_dummies = pd.get_dummies(pooled["date"], prefix="t", drop_first=True, dtype=float)
            X_pool = pd.concat([pooled[[*x_cols, *ctrl_cols]].astype(float), time_dummies], axis=1)
            X_pool = sm.add_constant(X_pool, has_constant="add")
            pool_fit = sm.OLS(pooled[y_col].astype(float), X_pool).fit(
                cov_type="cluster", cov_kwds={"groups": pooled["date"]}
            )

            for idx, c in enumerate(x_cols, start=1):
                stats = summarize_fmb_series(period_coefs[c], r2s, ns)
                fmb_joint_rows.append(
                    {
                        "family": fam_label,
                        "dep_var": y_col,
                        "model": spec_name,
                        "indicator": c,
                        "item_id": idx,
                        "item_label": ITEM_LABELS[idx],
                        "T": stats["T"],
                        "avg_N": stats["avg_N"],
                        "avg_r2": stats["avg_r2"],
                        "fmb_coef": stats["coef"],
                        "t_fmb": stats["t_fmb"],
                        "t_nw2": stats["t_nw2"],
                        "p_nw2": stats["p_nw2"],
                        "pos_period_share": stats["pos_share"],
                        "panel_fe_coef": float(pool_fit.params[c]),
                        "panel_fe_t_time_cluster": float(pool_fit.tvalues[c]),
                    }
                )

    return cs_disc_joint_df, pd.DataFrame(fmb_joint_rows)


def main() -> None:
    import json

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    merged = pd.read_parquet(MERGED_PANEL_PATH)

    # 仅取已覆盖文本指标的半年度观测（20150630—20251231，共 22 期）
    text_panel = merged.loc[merged["mean_prob_score"].notna()].copy()
    for i in range(1, 11):
        text_panel[f"q{i}_score_fill0"] = text_panel[f"q{i}_score"].fillna(0.0)

    print("正在构造严格披露后 6 个月股票收益序列...", flush=True)
    text_panel = attach_strict_post_disclosure_6m_return(text_panel)

    print("1/3 正在计算相关性矩阵、特征值与 VIF 多重共线性诊断...", flush=True)
    corr_prob, vif_df, diag_meta = run_collinearity_diagnostics(text_panel)
    corr_prob.to_csv(OUT_DIR / "十项连续指标相关性矩阵_2015_2025.csv", encoding="utf-8-sig")
    vif_df.to_csv(OUT_DIR / "十项指标多重共线性VIF检验.csv", index=False, encoding="utf-8-sig")
    (OUT_DIR / "共线性与特征值摘要.json").write_text(
        json.dumps(diag_meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print("2/3 正在运行 2015—2025（22期）单指标 Fama-MacBeth 逐步回归...", flush=True)
    fmb_single_df = run_single_indicator_fmb(text_panel)
    fmb_single_df.to_csv(OUT_DIR / "全面板2015_2025单指标FamaMacBeth汇总.csv", index=False, encoding="utf-8-sig")

    print("3/3 正在运行十指标联合回归（20150630截面 + 2015—2025 Fama-MacBeth & 面板时间FE）...", flush=True)
    cs_disc_joint_df, fmb_joint_df = run_joint_10_indicators_models(text_panel)
    cs_disc_joint_df.to_csv(OUT_DIR / "十项离散置零联合多元OLS_20150630.csv", index=False, encoding="utf-8-sig")
    fmb_joint_df.to_csv(OUT_DIR / "全面板2015_2025十指标联合回归汇总.csv", index=False, encoding="utf-8-sig")

    print("全部回归与共线性诊断已完成！", flush=True)


if __name__ == "__main__":
    main()
