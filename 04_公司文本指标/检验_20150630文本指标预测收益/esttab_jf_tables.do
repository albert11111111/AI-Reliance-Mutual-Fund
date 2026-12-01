*===============================================================================
* 极简顶刊回归出表脚本：reghdfe + asreg(FMB) + esttab 直接出表
* 样本：20150630—20251231（22期），剔除金融业，不缩尾
*===============================================================================

clear all
set more off
set linesize 120

local out "04_公司文本指标/检验_20150630文本指标预测收益/结果"
use "`out'/stock_text_panel_2015_2025.dta", clear
keep if is_financial == 0
xtset stock_id period_id

* asreg 不支持 i.ind_id 因子变量语法，预先生成行业虚拟变量
qui tabulate ind_id, generate(ind_d_)
drop ind_d_1

local ctrls  "size bm roa ret6m ep_ttm roe_ttm leverage asset_growth_yoy revenue_yoy tradable_cap_ratio"
local prob10 "q1_prob_score q2_prob_score q3_prob_score q4_prob_score q5_prob_score q6_prob_score q7_prob_score q8_prob_score q9_prob_score q10_prob_score"
local disc10 "q1_score_fill0 q2_score_fill0 q3_score_fill0 q4_score_fill0 q5_score_fill0 q6_score_fill0 q7_score_fill0 q8_score_fill0 q9_score_fill0 q10_score_fill0"

* 依次运行 Panel A（连续概率指标）与 Panel B（离散置零指标）并直接 esttab 出表
foreach panel in PanelA_Continuous PanelB_Discrete {
    if "`panel'" == "PanelA_Continuous" local xvars "`prob10'"
    else                                 local xvars "`disc10'"

    eststo clear

    * (1) Time FE，公司×时间双维聚类标准误
    qui eststo m1: reghdfe ret6m_fwd `xvars' `ctrls', absorb(period_id) vce(cluster stock_id period_id)
    qui estadd local ctrl_fe "Yes"
    qui estadd local time_fe "Yes"
    qui estadd local ind_fe  "No"
    qui estadd local it_fe   "No"
    qui estadd local firm_fe "No"

    * (2) Industry×Time FE（面板主基准），公司×时间双维聚类标准误
    qui eststo m2: reghdfe ret6m_fwd `xvars' `ctrls', absorb(ind_time_id) vce(cluster stock_id period_id)
    qui estadd local ctrl_fe "Yes"
    qui estadd local time_fe "No"
    qui estadd local ind_fe  "No"
    qui estadd local it_fe   "Yes"
    qui estadd local firm_fe "No"

    * (3) Fama-MacBeth (1973) + 行业固定效应 + Newey-West(2)
    * 注：行业虚拟变量多于期数 T=22 时 asreg 默认 df_r=T-K<0，按标准 FMB 时间序列自由度 T-1=21 修正以便正确标星
    qui eststo m3: asreg ret6m_fwd `xvars' `ctrls' ind_d_*, fmb newey(2)
    qui estadd scalar df_r = 21, replace
    qui estadd local ctrl_fe "Yes"
    qui estadd local time_fe "Implicit"
    qui estadd local ind_fe  "Yes"
    qui estadd local it_fe   "Implicit"
    qui estadd local firm_fe "No"

    * (4) Firm + Time FE（公司内稳健性），公司×时间双维聚类标准误
    qui eststo m4: reghdfe ret6m_fwd `xvars' `ctrls', absorb(stock_id period_id) vce(cluster stock_id period_id)
    qui estadd local ctrl_fe "Yes"
    qui estadd local time_fe "Yes"
    qui estadd local ind_fe  "No"
    qui estadd local it_fe   "No"
    qui estadd local firm_fe "Yes"

    * 控制台直接打印 + 导出 Word 可打开的 RTF 表格
    local est_opts `"keep(`xvars') b(4) t(2) star(* 0.10 ** 0.05 *** 0.01) mtitles("Time FE" "Ind×Time FE" "FMB (Ind FE)" "Firm+Time FE") noobs scalars("ctrl_fe Controls" "time_fe Time FE" "ind_fe Industry FE" "it_fe Ind×Time FE" "firm_fe Firm FE" "N Observations" "r2_a Adj. R2") sfmt(%9.0fc %9.0fc %9.0fc %9.0fc %9.0fc %9.0fc %9.3f) varwidth(16) modelwidth(13) nogaps"'

    di as text _n "================ Table 3: `panel' ================"
    esttab m1 m2 m3 m4, `est_opts'
    esttab m1 m2 m3 m4 using "`out'/Table3_`panel'.rtf", replace `est_opts'
}
