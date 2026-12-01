# MD&A Operating Signals and Future Six-Month Stock Returns (Stata 19.5 MP)

本报告严格按照顶级金融学期刊（*Journal of Finance* / *Journal of Financial Economics* / *Review of Financial Studies*）实证表格规范，基于 **StataNow 19.5 MP**（`reghdfe` + 标准 Fama-MacBeth `statsby`/`newey`）检验由 Qwen3.5-9B 从 A 股定期报告（MD&A）提取的 **10 项具象经营信号**（连续概率分与离散评级分双口径）对**未来 6 个月股票累计收益率（`ret6m_fwd`）**的横截面预测能力。

---

## 一、研究设计、连续指标构造原理与时间对齐

1. **样本与时间对齐**：2015H1–2025H2 沪深北 A 股（共 **22 个半年度截面**：`20150630`–`20251231`，全样本 89,703 行）。主回归**剔除金融业（中上协/证监会门类 `J` 共 2,060 行，保留非金融实业样本 87,643 行）**，且**不做缩尾处理**。直接按报告期末 `(stock_code, date)` 合并：`YYYY0630` 预测当年 7–12 月 `ret6m_fwd`，`YYYY1231` 预测次年 1–6 月 `ret6m_fwd`。
2. **连续概率指标（`prob_score`）如何构建**：
   Qwen3.5-9B 通过有限状态机（FSM）受限解码在评级位仅允许输出 `{P, Z, N, U}` 四个单 Token 之一（代码见 `../qwen_9b_gemini.py`）。脚本在该 Token 位置截取神经网络原始 **Logits** 并经 **Softmax** 得到精确四档概率分布 $(p_P, p_Z, p_N, p_U)$（和为 1），据此定义**期望方向得分**：
   $$\text{prob\_score} = (+1)\cdot p_P + (0)\cdot p_Z + (-1)\cdot p_N + (0)\cdot p_U = p_P - p_N \in [-1, +1]$$
   离散指标（`q_score`）则直接取离散字母映射：`P = +1, Z = 0, N = -1, U = NaN`（十项联合入模时将未提及 `U` 置 `0` 记作 `q_score_fill0`）。
3. **10 项经营维度**：`q1` 订单储备、`q2` 产品销量、`q3` 销售单价、`q4` 采购成本、`q5` 新品放量、`q6` 客户与出海、`q7` 产能与投产、`q8` 库存状态、`q9` 客户回款、`q10` 下期预期。
4. **控制变量**：`M1`：`size`, `bm`；`M2`：`M1` + `roa`, `ret6m`；`M3`（全财务 10 项）：`M2` + `ep_ttm`, `roe_ttm`, `leverage`, `asset_growth_yoy`, `revenue_yoy`, `tradable_cap_ratio`；`M5`：`M3` + `rec_change`（券商评级变动）。

---

## Table 1. Multicollinearity Diagnostics Across the Ten Operating Signals

*This table reports variance inflation factors (VIF), auxiliary regression $R^2$, and condition numbers for the 10 MD&A operating signals over 2015H1–2025H2 (89,703 firm-half-year observations). Columns (1) and (2) evaluate the 10 continuous probability signals (`prob_score`) and 10 zero-filled discrete signals (`score_fill0`), respectively. Column (3) reports VIFs for the 10 continuous signals when jointly included with all 10 accounting and market control variables (`M3`).*

| Signal | Operating Dimension | Continuous 10 Signals<br>VIF (1) | Discrete (`U=0`) 10 Signals<br>VIF (2) | Continuous 10 + Controls<br>VIF (3) | Auxiliary $R^2$<br>(4) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `q1` | 订单储备 (Order Backlog) | 1.67 | 1.63 | 1.67 | 0.401 |
| `q2` | 产品销量 (Sales Volume) | 1.58 | 1.55 | 1.58 | 0.367 |
| `q6` | 客户与出海 (Clients & Overseas) | 1.30 | 1.27 | 1.31 | 0.235 |
| `q5` | 新品放量 (New Product Ramp-up) | 1.26 | 1.23 | 1.27 | 0.210 |
| `q7` | 产能与投产 (Capacity & Capex) | 1.16 | 1.14 | 1.18 | 0.151 |
| `q10` | 下期预期 (Forward Guidance) | 1.12 | 1.10 | 1.12 | 0.108 |
| `q3` | 销售单价 (Selling Price) | 1.05 | 1.04 | 1.05 | 0.047 |
| `q9` | 客户回款 (Receivables Collection) | 1.03 | 1.03 | 1.03 | 0.029 |
| `q4` | 采购成本 (Input Costs) | 1.02 | 1.02 | 1.03 | 0.027 |
| `q8` | 库存状态 (Inventory Health) | 1.02 | 1.02 | 1.02 | 0.020 |
| **Summary** | **Condition Number ($\kappa$) / PC1 Share** | **2.48 / 25.4%** | **2.40 / 24.5%** | **—** | **Max VIF = 1.67** |

---

## Table 2. Single-Signal Fama-MacBeth Regressions of Future 6-Month Stock Returns

*This table reports Fama-MacBeth (1973) cross-sectional regression estimates of future 6-month cumulative stock returns (`ret6m_fwd`) on each individual MD&A operating signal across 22 semi-annual cross-sections from 2015H1 to 2025H2. Financial firms (CSRC/CAPCO sector `J`) are excluded, and no variables are winsorized. Each cell reports the time-series mean slope coefficient from 22 cross-sectional regressions, with Newey-West (lag = 2) $t$-statistics in parentheses below. Columns (1)–(5) progressively add controls: (1) Univariate; (2) `size`, `bm`; (3) adds `roa`, `ret6m`; (4) adds `ep_ttm`, `roe_ttm`, `leverage`, `asset_growth_yoy`, `revenue_yoy`, `tradable_cap_ratio`; (5) further adds analyst rating change `rec_change`. `*, **, ***` denote significance at the 10%, 5%, and 1% levels, respectively.*

### Panel A. Continuous Probability Signals (`q1_prob_score`–`q10_prob_score` & Composite Mean)

| Dependent Variable: `ret6m_fwd` | (1)<br>Univariate | (2)<br>+Size, BM | (3)<br>+ROA, Ret6m | (4)<br>+All 10 Fin. | (5)<br>+Rec. Change |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`mean_prob_score`（综合均值）** | **0.0758\*\*\***<br>(3.92) | **0.0911\*\*\***<br>(8.39) | **0.0836\*\*\***<br>(9.08) | **0.0865\*\*\***<br>(9.07) | **0.0857\*\*\***<br>(9.54) |
| **`q10_prob_score`（下期预期）** | **0.0231\*\*\***<br>(3.67) | **0.0255\*\*\***<br>(7.08) | **0.0248\*\*\***<br>(8.02) | **0.0251\*\*\***<br>(7.80) | **0.0220\*\*\***<br>(5.67) |
| **`q3_prob_score`（销售单价）** | **0.0269\*\*\***<br>(4.56) | **0.0283\*\*\***<br>(6.23) | **0.0276\*\*\***<br>(6.15) | **0.0271\*\*\***<br>(6.15) | **0.0298\*\*\***<br>(5.87) |
| **`q2_prob_score`（产品销量）** | **0.0201\*\*\***<br>(3.22) | **0.0232\*\*\***<br>(5.48) | **0.0219\*\*\***<br>(5.58) | **0.0226\*\*\***<br>(6.10) | **0.0221\*\*\***<br>(5.40) |
| **`q1_prob_score`（订单储备）** | **0.0269\*\*\***<br>(3.70) | **0.0289\*\*\***<br>(5.53) | **0.0267\*\*\***<br>(5.21) | **0.0283\*\*\***<br>(5.70) | **0.0283\*\*\***<br>(4.67) |
| **`q5_prob_score`（新品放量）** | **0.0206\*\***<br>(2.56) | **0.0265\*\*\***<br>(5.50) | **0.0233\*\*\***<br>(4.62) | **0.0239\*\*\***<br>(4.81) | **0.0183\*\*\***<br>(3.85) |
| **`q9_prob_score`（客户回款）** | **0.0080\*\*\***<br>(3.98) | **0.0088\*\*\***<br>(5.86) | **0.0070\*\*\***<br>(4.66) | **0.0072\*\*\***<br>(4.68) | **0.0086\*\*\***<br>(5.18) |
| **`q6_prob_score`（客户与出海）** | 0.0127\*<br>(1.89) | **0.0180\*\*\***<br>(4.55) | **0.0150\*\*\***<br>(4.03) | **0.0160\*\*\***<br>(4.37) | **0.0112\*\*\***<br>(3.61) |
| **`q7_prob_score`（产能与投产）** | 0.0157\*<br>(1.95) | **0.0209\*\*\***<br>(4.12) | **0.0185\*\*\***<br>(3.74) | **0.0185\*\*\***<br>(3.68) | **0.0156\*\***<br>(2.45) |
| `q8_prob_score`（库存状态） | 0.0032<br>(0.89) | 0.0042<br>(1.37) | 0.0040<br>(1.29) | 0.0039<br>(1.26) | 0.0031<br>(0.64) |
| `q4_prob_score`（采购成本） | 0.0011<br>(0.19) | 0.0016<br>(0.34) | 0.0003<br>(0.07) | 0.0008<br>(0.17) | 0.0011<br>(0.24) |
| **Controls** | **No** | **Size, BM** | **Core 4** | **All 10 Fin.** | **All 11** |
| **Avg. Firms per Period** | **3,854** | **3,728** | **3,153** | **3,126** | **1,505** |
| **Periods ($T$)** | **22** | **22** | **22** | **22** | **22** |

### Panel B. Discrete Rating Signals (`q1_score`–`q10_score` $\in \{-1, 0, +1\}$, Disclosed Subsamples)

| Dependent Variable: `ret6m_fwd` | (1)<br>Univariate | (2)<br>+Size, BM | (3)<br>+ROA, Ret6m | (4)<br>+All 10 Fin. | (5)<br>+Rec. Change |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`mean_discrete_score`（综合均值）** | **0.0441\*\*\***<br>(4.12) | **0.0492\*\*\***<br>(8.26) | **0.0450\*\*\***<br>(8.68) | **0.0468\*\*\***<br>(8.26) | **0.0489\*\*\***<br>(11.17) |
| **`q10_score`（下期预期）** | **0.0193\*\*\***<br>(3.41) | **0.0210\*\*\***<br>(6.47) | **0.0205\*\*\***<br>(7.61) | **0.0208\*\*\***<br>(7.51) | **0.0185\*\*\***<br>(5.52) |
| **`q1_score`（订单储备）** | **0.0262\*\*\***<br>(3.96) | **0.0275\*\*\***<br>(5.94) | **0.0256\*\*\***<br>(5.70) | **0.0267\*\*\***<br>(6.17) | **0.0284\*\*\***<br>(5.98) |
| **`q2_score`（产品销量）** | **0.0187\*\*\***<br>(3.18) | **0.0213\*\*\***<br>(5.42) | **0.0203\*\*\***<br>(5.62) | **0.0208\*\*\***<br>(6.16) | **0.0209\*\*\***<br>(5.80) |
| **`q3_score`（销售单价）** | **0.0256\*\*\***<br>(4.23) | **0.0279\*\*\***<br>(6.10) | **0.0281\*\*\***<br>(5.68) | **0.0279\*\*\***<br>(5.96) | **0.0300\*\*\***<br>(6.18) |
| **`q5_score`（新品放量）** | **0.0151\*\*\***<br>(2.88) | **0.0173\*\*\***<br>(6.20) | **0.0148\*\*\***<br>(5.29) | **0.0150\*\*\***<br>(5.09) | **0.0082\*\***<br>(2.17) |
| **`q9_score`（客户回款）** | **0.0072\*\*\***<br>(3.89) | **0.0079\*\*\***<br>(5.55) | **0.0062\*\*\***<br>(4.31) | **0.0061\*\*\***<br>(4.58) | **0.0073\*\*\***<br>(4.30) |
| **`q7_score`（产能与投产）** | 0.0114\*<br>(1.96) | **0.0146\*\*\***<br>(4.32) | **0.0128\*\*\***<br>(3.97) | **0.0127\*\*\***<br>(3.87) | **0.0111\*\*\***<br>(3.03) |
| **`q6_score`（客户与出海）** | 0.0085\*<br>(1.74) | **0.0108\*\*\***<br>(2.91) | **0.0076\*\***<br>(2.07) | **0.0086\*\***<br>(2.20) | 0.0036<br>(0.70) |
| `q8_score`（库存状态） | 0.0027<br>(0.80) | 0.0037<br>(1.35) | 0.0040<br>(1.44) | 0.0040<br>(1.47) | 0.0027<br>(0.66) |
| `q4_score`（采购成本） | 0.0019<br>(0.36) | 0.0023<br>(0.48) | 0.0008<br>(0.18) | 0.0011<br>(0.24) | 0.0022<br>(0.59) |
| **Controls** | **No** | **Size, BM** | **Core 4** | **All 10 Fin.** | **All 11** |
| **Periods ($T$)** | **22** | **22** | **22** | **22** | **22** |

---

## Table 3. Joint Multivariate Regressions of All Ten Operating Signals on Future 6-Month Returns

*This table reports multivariate regressions in which all 10 MD&A operating signals are simultaneously included alongside all 10 accounting and market control variables (`size`, `bm`, `roa`, `ret6m`, `ep_ttm`, `roe_ttm`, `leverage`, `asset_growth_yoy`, `revenue_yoy`, `tradable_cap_ratio`). Sample covers non-financial A-share firms over 2015H1–2025H2 (22 half-years), unwinsorized. Panel A uses the 10 continuous probability signals; Panel B uses the 10 zero-filled discrete signals (`U = 0`); Panel C reports separate regressions for the composite indices (`mean_prob_score` and `mean_discrete_score`). Columns (1), (2), and (4) are estimated via `reghdfe` with two-way clustered standard errors by firm and half-year (`vce(cluster stock_id period_id)`). Column (3) reports Fama-MacBeth (1973) cross-sectional regressions with industry fixed effects and Newey-West (lag = 2) $t$-statistics. Industry classification follows CAPCO/CSRC standards (2-digit for manufacturing `C`, 1-letter sector for non-manufacturing). `*, **, ***` indicate significance at 10%, 5%, and 1% levels.*

### Panel A. All 10 Continuous Probability Signals Simultaneously (`q1_prob_score`–`q10_prob_score`)

| Dependent Variable: `ret6m_fwd` | (1)<br>Panel OLS<br>Time FE | (2)<br>Panel OLS<br>**Ind × Time FE** | (3)<br>**Fama-MacBeth**<br>**Ind FE** | (4)<br>Panel OLS<br>Firm + Time FE |
| :--- | :---: | :---: | :---: | :---: |
| **`q10_prob_score`（下期预期）** | **0.0148\*\*\***<br>(4.71) | **0.0146\*\*\***<br>(5.45) | **0.0156\*\*\***<br>(8.68) | **0.0166\*\*\***<br>(5.40) |
| **`q3_prob_score`（销售单价）** | **0.0240\*\*\***<br>(5.13) | **0.0241\*\*\***<br>(5.17) | **0.0201\*\*\***<br>(5.66) | **0.0305\*\*\***<br>(5.72) |
| **`q2_prob_score`（产品销量）** | **0.0111\*\*\***<br>(4.46) | **0.0120\*\*\***<br>(5.27) | **0.0125\*\*\***<br>(4.53) | **0.0100\*\*\***<br>(4.52) |
| **`q1_prob_score`（订单储备）** | **0.0144\*\*\***<br>(2.98) | **0.0124\*\*\***<br>(3.55) | **0.0110\*\*\***<br>(3.45) | **0.0154\*\*\***<br>(4.65) |
| **`q5_prob_score`（新品放量）** | **0.0148\*\*\***<br>(2.94) | **0.0103\*\*\***<br>(2.63) | **0.0083\*\*\***<br>(2.90) | **0.0081\*\*\***<br>(2.82) |
| `q9_prob_score`（客户回款） | 0.0028<br>(1.29) | 0.0035<br>(1.57) | 0.0033\*<br>(1.75) | 0.0022<br>(1.05) |
| `q7_prob_score`（产能与投产） | 0.0064<br>(1.41) | 0.0060<br>(1.57) | 0.0043<br>(1.38) | **0.0095\*\***<br>(2.42) |
| `q8_prob_score`（库存状态） | -0.0015<br>(-0.35) | 0.0006<br>(0.21) | 0.0024<br>(1.25) | 0.0010<br>(0.32) |
| `q4_prob_score`（采购成本） | -0.0035<br>(-0.60) | -0.0014<br>(-0.44) | 0.0017<br>(0.54) | -0.0031<br>(-0.67) |
| `q6_prob_score`（客户与出海） | -0.0016<br>(-0.32) | -0.0033<br>(-0.76) | -0.0021<br>(-0.57) | -0.0027<br>(-0.65) |
| **Controls (All 10 Fin.)** | **Yes** | **Yes** | **Yes** | **Yes** |
| **Time FE** | **Yes** | **No** | **Implicit** | **Yes** |
| **Industry FE** | **No** | **No** | **Yes** | **No** |
| **Industry × Time FE** | **No** | **Yes** | **Implicit** | **No** |
| **Firm FE** | **No** | **No** | **No** | **Yes** |
| **SE / $t$-stat** | **Firm & Time** | **Firm & Time** | **NW (lag=2)** | **Firm & Time** |
| **Observations** | **68,777** | **68,743** | **68,765 ($T=22$)** | **68,709** |
| **Adj. $R^2$ / Avg. Adj. $R^2$** | **0.133** | **0.194** | **0.140** | **0.194** |

### Panel B. All 10 Discrete Rating Signals Simultaneously (`q1_score_fill0`–`q10_score_fill0`, `U = 0`)

| Dependent Variable: `ret6m_fwd` | (1)<br>Panel OLS<br>Time FE | (2)<br>Panel OLS<br>**Ind × Time FE** | (3)<br>**Fama-MacBeth**<br>**Ind FE** | (4)<br>Panel OLS<br>Firm + Time FE |
| :--- | :---: | :---: | :---: | :---: |
| **`q10_score_fill0`（下期预期）** | **0.0115\*\*\***<br>(4.46) | **0.0111\*\*\***<br>(5.11) | **0.0127\*\*\***<br>(8.24) | **0.0126\*\*\***<br>(4.94) |
| **`q3_score_fill0`（销售单价）** | **0.0235\*\*\***<br>(5.15) | **0.0234\*\*\***<br>(5.18) | **0.0196\*\*\***<br>(5.74) | **0.0293\*\*\***<br>(5.69) |
| **`q2_score_fill0`（产品销量）** | **0.0110\*\*\***<br>(4.68) | **0.0118\*\*\***<br>(5.56) | **0.0120\*\*\***<br>(4.48) | **0.0102\*\*\***<br>(4.89) |
| **`q1_score_fill0`（订单储备）** | **0.0145\*\*\***<br>(3.03) | **0.0127\*\*\***<br>(3.59) | **0.0114\*\*\***<br>(3.60) | **0.0150\*\*\***<br>(4.61) |
| **`q5_score_fill0`（新品放量）** | **0.0124\*\*\***<br>(2.91) | **0.0085\*\***<br>(2.53) | **0.0067\*\*\***<br>(2.61) | **0.0065\*\***<br>(2.52) |
| `q9_score_fill0`（客户回款） | 0.0024<br>(1.20) | 0.0031<br>(1.46) | 0.0030<br>(1.66) | 0.0018<br>(0.91) |
| `q7_score_fill0`（产能与投产） | 0.0057<br>(1.51) | 0.0051<br>(1.62) | 0.0036<br>(1.37) | **0.0087\*\*\***<br>(2.80) |
| `q8_score_fill0`（库存状态） | -0.0004<br>(-0.10) | 0.0016<br>(0.63) | 0.0028\*<br>(1.69) | 0.0017<br>(0.57) |
| `q4_score_fill0`（采购成本） | -0.0033<br>(-0.60) | -0.0011<br>(-0.38) | 0.0015<br>(0.49) | -0.0029<br>(-0.65) |
| `q6_score_fill0`（客户与出海） | -0.0017<br>(-0.35) | -0.0034<br>(-0.83) | -0.0020<br>(-0.59) | -0.0029<br>(-0.73) |
| **Controls (All 10 Fin.)** | **Yes** | **Yes** | **Yes** | **Yes** |
| **Time FE** | **Yes** | **No** | **Implicit** | **Yes** |
| **Industry FE** | **No** | **No** | **Yes** | **No** |
| **Industry × Time FE** | **No** | **Yes** | **Implicit** | **No** |
| **Firm FE** | **No** | **No** | **No** | **Yes** |
| **SE / $t$-stat** | **Firm & Time** | **Firm & Time** | **NW (lag=2)** | **Firm & Time** |
| **Observations** | **68,777** | **68,743** | **68,765 ($T=22$)** | **68,709** |
| **Adj. $R^2$ / Avg. Adj. $R^2$** | **0.133** | **0.193** | **0.140** | **0.193** |

### Panel C. Composite Text Indices (Separate Regressions)

| Dependent Variable: `ret6m_fwd` | (1)<br>Panel OLS<br>Time FE | (2)<br>Panel OLS<br>**Ind × Time FE** | (3)<br>**Fama-MacBeth**<br>**Ind FE** | (4)<br>Panel OLS<br>Firm + Time FE |
| :--- | :---: | :---: | :---: | :---: |
| **`mean_prob_score`（连续均值）** | **0.0905\*\*\***<br>(7.79) | **0.0854\*\*\***<br>(7.62) | **0.0822\*\*\***<br>(9.19) | **0.0926\*\*\***<br>(12.17) |
| *Observations / Adj. $R^2$* | *68,777 / 0.132* | *68,743 / 0.192* | *68,765 / 0.138* | *68,709 / 0.192* |
| **`mean_discrete_score`（离散均值）** | **0.0445\*\*\***<br>(6.10) | **0.0440\*\*\***<br>(6.00) | **0.0465\*\*\***<br>(8.36) | **0.0461\*\*\***<br>(8.36) |
| *Observations / Adj. $R^2$* | *64,959 / 0.129* | *64,925 / 0.189* | *64,947 / 0.136* | *64,876 / 0.191* |

---

## 五、复现脚本与一键运行命令

| 文件路径 | 说明 |
| --- | --- |
| `export_stata_panel.py` | 导出 Stata 19.5 格式面板 `结果/stock_text_panel_2015_2025.dta`（含历史行业分类与金融业标记） |
| `run_fmb_and_fe_stata.do` | Stata 标准 Fama-MacBeth 单指标回归（输出 `结果/stata_table3_fmb_single.csv`） |
| `run_reghdfe_fmb_jf_tables.do` | Stata `reghdfe` + 双维聚类 + 含行业 FE 的 Fama-MacBeth 顶刊主表脚本（输出 `结果/stata_reghdfe_jf_tables.csv`） |

```bash
/opt/homebrew/Caskroom/miniconda/base/envs/fund-manager/bin/python "04_公司文本指标/检验_20150630文本指标预测收益/export_stata_panel.py"
/Applications/StataNow/StataMP.app/Contents/MacOS/stata-mp -b do "04_公司文本指标/检验_20150630文本指标预测收益/run_fmb_and_fe_stata.do"
/Applications/StataNow/StataMP.app/Contents/MacOS/stata-mp -b do "04_公司文本指标/检验_20150630文本指标预测收益/run_reghdfe_fmb_jf_tables.do"
```
