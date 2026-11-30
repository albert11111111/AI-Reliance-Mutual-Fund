#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""符合主流资产定价实证规范的股价预测回归检验脚本（含固定效应、截面缩尾与双维聚类标准误）。

核心计量规范：
1. 历史行业分类（Point-in-Time）：按 ImplementDate <= asof 向后匹配中上协行业分类（P0221，缺项以证监会2012版 P0207 补齐），
   采用中国实证研究通行口径：制造业取大类（前3位，如 C39），非制造业取门类（首字母，如 J）。
2. 缩尾处理（无前视偏差）：对连续控制变量在每个半年度截面 t 内部进行 1% / 99% 缩尾；
   被解释变量股票收益率（ret6m_fwd 与严格披露后 6M 收益 ret6m_post_disc）保持原始值不缩尾，避免截断右尾收益扭曲期望回报。
3. 四套标准模型设定（同时检验综合均值指标与 10 项指标联合入模）：
   - Panel_TimeFE：半年度时间固定效应 + 公司与时间双维聚类标准误（Petersen 2009 / CGM 2011）
   - Panel_IndTimeFE（基准）：行业 × 时间交互固定效应 + 公司与时间双维聚类标准误
   - FMB_IndFE（基准）：逐期含行业固定效应的 Fama-MacBeth 截面回归 + Newey-West (maxlags=2) t 统计量
   - Panel_FirmTimeFE（仅作公司内稳健性参考）：公司个体固定效应 + 时间固定效应 + 双维聚类标准误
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
INDUSTRY_PATH = ROOT / "历史中间过程归档/01_核心构建流水线/面板数据整合/市场明细/上市公司行业分类.parquet"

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

PROB_COLS = [f"q{i}_prob_score" for i in range(1, 11)]
CORE_CONTROLS = ["size", "bm", "roa", "ret6m"]
FULL_FIN_CONTROLS = [
    "size", "bm", "roa", "ret6m", "ep_ttm", "roe_ttm",
    "leverage", "asset_growth_yoy", "revenue_yoy", "tradable_cap_ratio",
]


def attach_pit_industry(panel: pd.DataFrame) -> pd.DataFrame:
    """按 ImplementDate <= asof 为每条股票半年度记录匹配历史行业代码（制造业取前3位，非制造业取首字母）。"""
    ind_raw = pd.read_parquet(INDUSTRY_PATH, columns=["Symbol", "IndustryClassificationID", "ImplementDate", "IndustryCode"])
    ind_raw["stock_code"] = ind_raw["Symbol"].astype(str).str.strip().str.zfill(6)
    ind_raw["impl"] = pd.to_datetime(ind_raw["ImplementDate"], errors="coerce")

    def merge_one_std(base: pd.DataFrame, std_id: str, col_out: str) -> pd.DataFrame:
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

    out = merge_one_std(panel, "P0221", "ind_capco")
    out = merge_one_std(out, "P0207", "ind_csrc2012")
    raw_code = out["ind_capco"].fillna(out["ind_csrc2012"]).astype("string")
    # 中国实证通用行业口径：制造业（C开头）细分至大类（如 C39），其余行业取门类（首字母）
    out["industry_std"] = np.where(raw_code.str.startswith("C", na=False), raw_code.str[:3], raw_code.str[:1])
    out["industry_std"] = pd.Series(out["industry_std"], index=out.index).replace({"nan": np.nan, "<NA>": np.nan, "": np.nan})
    return out.sort_values(["stock_code", "date"]).reset_index(drop=True)


def attach_post_disclosure_return(panel: pd.DataFrame) -> pd.DataFrame:
    """计算法定披露截止日后 6 个月累计收益率（半年报取 9月—次年2月，年报取次年 5月—10月）。"""
    monthly = pd.read_parquet(MONTHLY_RET_PATH, columns=["stock_code", "month", "Mretwd"]).sort_values(["stock_code", "month"])
    monthly["ym"] = monthly["month"].dt.year * 12 + monthly["month"].dt.month
    monthly["gross"] = 1.0 + monthly["Mretwd"]

    pieces = []
    for code, grp in monthly.groupby("stock_code", sort=False):
        ym_arr = grp["ym"].to_numpy()
        g_arr = grp["gross"].to_numpy()
        v_arr = grp["Mretwd"].notna().to_numpy()
        n = len(grp)
        ret6 = np.full(n, np.nan)
        for idx in range(n - 5):
            if ym_arr[idx + 5] - ym_arr[idx] == 5 and v_arr[idx : idx + 6].all():
                ret6[idx] = float(np.prod(g_arr[idx : idx + 6]) - 1.0)
        pieces.append(pd.DataFrame({"stock_code": code, "start_ym": ym_arr, "ret6m_post_disc": ret6}))

    fwd = pd.concat(pieces, ignore_index=True)
    year_part = panel["date"] // 10000
    md_part = panel["date"] % 10000
    start_ym = np.where(md_part == 630, year_part * 12 + 9, (year_part + 1) * 12 + 5)
    out = panel.assign(start_ym=start_ym).merge(fwd, on=["stock_code", "start_ym"], how="left", validate="m:1")
    return out.drop(columns=["start_ym"])


def winsorize_cross_section(df: pd.DataFrame, cols: list[str], lower: float = 0.01, upper: float = 0.99) -> pd.DataFrame:
    """在每个半年度截面 date 内部对连续控制变量执行 1%/99% 缩尾（不跨期使用未来分布）。"""
    out = df.copy()
    for col in cols:
        q_low = out.groupby("date")[col].transform(lambda s: s.quantile(lower))
        q_high = out.groupby("date")[col].transform(lambda s: s.quantile(upper))
        out[col] = out[col].clip(lower=q_low, upper=q_high)
    return out


def two_way_clustered_ols(X: np.ndarray, y: np.ndarray, g1: np.ndarray, g2: np.ndarray, df_absorbed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """基于 Cameron-Gelbach-Miller (2011) 公式计算去均值（FWL）后的双维聚类标准误与 t 统计量。"""
    n, k = X.shape
    xtx_inv = np.linalg.pinv(X.T @ X)
    beta = xtx_inv @ (X.T @ y)
    resid = y - X @ beta
    scores = X * resid[:, None]

    def cluster_meat(groups: np.ndarray) -> tuple[np.ndarray, int]:
        codes, uniques = pd.factorize(groups)
        g_cnt = len(uniques)
        summed = np.zeros((g_cnt, k), dtype=float)
        np.add.at(summed, codes, scores)
        # 有限样本小聚类自由度修正
        dof_adj = (g_cnt / max(g_cnt - 1, 1)) * ((n - 1) / max(n - k - df_absorbed, 1))
        return dof_adj * (summed.T @ summed), g_cnt

    meat1, _ = cluster_meat(g1)
    meat2, _ = cluster_meat(g2)
    inter_groups = pd.Series(g1).astype(str) + "_" + pd.Series(g2).astype(str)
    meat12, _ = cluster_meat(inter_groups.to_numpy())

    vcov = xtx_inv @ (meat1 + meat2 - meat12) @ xtx_inv
    # 若双维方差减法出现极小负特征值，按 CGM 常规取正半定修正
    eigvals, eigvecs = np.linalg.eigh(vcov)
    vcov_psd = eigvecs @ np.diag(np.maximum(eigvals, 0.0)) @ eigvecs.T
    se = np.sqrt(np.diag(vcov_psd))
    t_stats = beta / se
    return beta, se, t_stats


def demean_single_fe(frame: pd.DataFrame, cols: list[str], group_col: str) -> tuple[np.ndarray, int]:
    """按单组固定效应（如 date 或 industry×date）组内去均值，并剔除孤立单观测组。"""
    counts = frame.groupby(group_col)[group_col].transform("size")
    valid = frame.loc[counts >= 2].copy()
    group_means = valid.groupby(group_col)[cols].transform("mean")
    demeaned = (valid[cols] - group_means).to_numpy(dtype=float)
    n_groups = int(valid[group_col].nunique())
    return valid, demeaned, n_groups


def demean_two_way_fe(frame: pd.DataFrame, cols: list[str], g1_col: str, g2_col: str, max_iter: int = 80, tol: float = 1e-10) -> tuple[pd.DataFrame, np.ndarray, int]:
    """交替投影法（Alternating Projections）精确吸收公司个体 + 时间双向固定效应。"""
    # 反复剔除任一维度仅出现 1 次的孤立观测（singleton）
    valid = frame.copy()
    while True:
        c1 = valid.groupby(g1_col)[g1_col].transform("size")
        c2 = valid.groupby(g2_col)[g2_col].transform("size")
        keep = (c1 >= 2) & (c2 >= 2)
        if keep.all():
            break
        valid = valid.loc[keep].copy()

    arr = valid[cols].to_numpy(dtype=float).copy()
    idx1, n1 = pd.factorize(valid[g1_col])
    idx2, n2 = pd.factorize(valid[g2_col])
    cnt1 = np.bincount(idx1).astype(float)[:, None]
    cnt2 = np.bincount(idx2).astype(float)[:, None]

    for _ in range(max_iter):
        prev = arr.copy()
        s1 = np.zeros((len(n1), arr.shape[1]), dtype=float)
        np.add.at(s1, idx1, arr)
        arr -= (s1 / cnt1)[idx1]

        s2 = np.zeros((len(n2), arr.shape[1]), dtype=float)
        np.add.at(s2, idx2, arr)
        arr -= (s2 / cnt2)[idx2]

        if np.max(np.abs(arr - prev)) < tol:
            break

    df_absorbed = len(n1) + len(n2) - 1
    return valid, arr, df_absorbed


def run_panel_fe_spec(df: pd.DataFrame, y_col: str, x_cols: list[str], ctrl_cols: list[str], fe_mode: str) -> dict:
    """运行带指定固定效应与公司×时间双维聚类标准误的面板回归。"""
    all_vars = [y_col, *x_cols, *ctrl_cols]
    meta_cols = ["stock_code", "date", "industry_std"]
    sub = df[[*meta_cols, *all_vars]].dropna().copy()
    sub["ind_time"] = sub["industry_std"].astype(str) + "_" + sub["date"].astype(str)

    if fe_mode == "TimeFE":
        valid, mat, df_abs = demean_single_fe(sub, all_vars, "date")
    elif fe_mode == "IndTimeFE":
        valid, mat, df_abs = demean_single_fe(sub, all_vars, "ind_time")
    elif fe_mode == "FirmTimeFE":
        valid, mat, df_abs = demean_two_way_fe(sub, all_vars, "stock_code", "date")
    else:
        raise ValueError(f"不支持的固定效应模式：{fe_mode}")

    y_dm = mat[:, 0]
    X_dm = mat[:, 1:]
    beta, se, t_stats = two_way_clustered_ols(
        X_dm, y_dm, valid["stock_code"].to_numpy(), valid["date"].to_numpy(), df_abs
    )
    resid = y_dm - X_dm @ beta
    within_r2 = float(1.0 - np.sum(resid**2) / np.sum(y_dm**2))

    res_map = {}
    for idx, col in enumerate(x_cols):
        res_map[col] = {
            "N": len(valid),
            "T": int(valid["date"].nunique()),
            "within_r2": within_r2,
            "coef": float(beta[idx]),
            "se": float(se[idx]),
            "t_stat": float(t_stats[idx]),
        }
    return res_map


def run_fmb_with_industry_fe(df: pd.DataFrame, y_col: str, x_cols: list[str], ctrl_cols: list[str]) -> dict:
    """逐期运行含行业固定效应的 Fama-MacBeth 截面回归，并报告 Newey-West (maxlags=2) t 统计量。"""
    all_vars = [y_col, *x_cols, *ctrl_cols]
    sub_all = df[["date", "industry_std", *all_vars]].dropna().copy()
    periods = sorted(sub_all["date"].unique())

    slopes = {c: [] for c in x_cols}
    ns = []
    for dt in periods:
        cs = sub_all.loc[sub_all["date"] == dt]
        valid, mat, _ = demean_single_fe(cs, all_vars, "industry_std")
        if len(valid) < len(x_cols) + len(ctrl_cols) + 30:
            continue
        y_dm = mat[:, 0]
        X_dm = mat[:, 1:]
        beta = np.linalg.pinv(X_dm.T @ X_dm) @ (X_dm.T @ y_dm)
        for idx, col in enumerate(x_cols):
            slopes[col].append(float(beta[idx]))
        ns.append(len(valid))

    res_map = {}
    for col in x_cols:
        arr = np.asarray(slopes[col], dtype=float)
        ones = np.ones((len(arr), 1))
        nw = sm.OLS(arr, ones).fit(cov_type="HAC", cov_kwds={"maxlags": 2})
        res_map[col] = {
            "N": int(round(float(np.mean(ns)))),
            "T": len(arr),
            "within_r2": np.nan,
            "coef": float(nw.params[0]),
            "se": float(nw.bse[0]),
            "t_stat": float(nw.tvalues[0]),
        }
    return res_map


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    panel = pd.read_parquet(MERGED_PANEL_PATH)
    panel = panel.loc[panel["mean_prob_score"].notna()].copy()
    panel = attach_pit_industry(panel)
    panel = attach_post_disclosure_return(panel)
    panel = winsorize_cross_section(panel, FULL_FIN_CONTROLS + ["rec_change"])

    records = []

    # 1. 综合文本均值指标（mean_prob_score & mean_discrete_score）在四套标准设定下的表现
    for y_col, y_label in [("ret6m_fwd", "下一半年收益(ret6m_fwd)"), ("ret6m_post_disc", "严格披露后6M收益(ret6m_post_disc)")]:
        for x_col, x_label in [("mean_prob_score", "十项连续概率均值"), ("mean_discrete_score", "十项离散均值")]:
            for ctrl_name, ctrls in [("基准四控制", CORE_CONTROLS), ("全财务十控制", FULL_FIN_CONTROLS)]:
                for mode in ["TimeFE", "IndTimeFE", "FirmTimeFE"]:
                    out = run_panel_fe_spec(panel, y_col, [x_col], ctrls, mode)[x_col]
                    records.append({"block": "综合指标", "y": y_label, "controls": ctrl_name, "spec": f"Panel_{mode}", "indicator": x_col, "label": x_label, **out})
                out_fmb = run_fmb_with_industry_fe(panel, y_col, [x_col], ctrls)[x_col]
                records.append({"block": "综合指标", "y": y_label, "controls": ctrl_name, "spec": "FMB_IndFE_NW2", "indicator": x_col, "label": x_label, **out_fmb})

    # 2. 十项连续概率指标联合入模（同时放入 q1..q10 + 全财务十控制），检验行业×时间FE与FMB+行业FE
    for y_col, y_label in [("ret6m_fwd", "下一半年收益(ret6m_fwd)"), ("ret6m_post_disc", "严格披露后6M收益(ret6m_post_disc)")]:
        for mode in ["TimeFE", "IndTimeFE", "FirmTimeFE"]:
            out_dict = run_panel_fe_spec(panel, y_col, PROB_COLS, FULL_FIN_CONTROLS, mode)
            for idx, col in enumerate(PROB_COLS, start=1):
                records.append({"block": "十项联合", "y": y_label, "controls": "全财务十控制", "spec": f"Panel_{mode}", "indicator": col, "label": ITEM_LABELS[idx], **out_dict[col]})
        out_fmb_dict = run_fmb_with_industry_fe(panel, y_col, PROB_COLS, FULL_FIN_CONTROLS)
        for idx, col in enumerate(PROB_COLS, start=1):
            records.append({"block": "十项联合", "y": y_label, "controls": "全财务十控制", "spec": "FMB_IndFE_NW2", "indicator": col, "label": ITEM_LABELS[idx], **out_fmb_dict[col]})

    result_df = pd.DataFrame(records)
    out_path = OUT_DIR / "标准资产定价固定效应回归汇总_2015_2025.csv"
    result_df.to_csv(out_path, index=False, encoding="utf-8-sig")
    print(f"已完成标准资产定价固定效应回归并保存：{out_path.relative_to(ROOT)}（共 {len(result_df)} 行）")


if __name__ == "__main__":
    main()
