*===============================================================================
* 顶刊（JF/JFE/RFS）股价预测回归极简出表脚本：reghdfe + asreg(FMB) + esttab -> Excel
* 样本：20150630—20251231（22期），剔除金融业（is_financial == 0），不缩尾
* 输出：单个 Excel 工作簿（每张回归表一个 Sheet），不生成 RTF 文件
*===============================================================================

clear all
set more off
set linesize 120

local out  "04_公司文本指标/检验_20150630文本指标预测收益/结果"
local xlsx "`out'/JF_Regression_Tables.xlsx"
cap erase "`xlsx'"

use "`out'/stock_text_panel_2015_2025.dta", clear
keep if is_financial == 0
xtset stock_id period_id

* asreg 不支持 i.ind_id 因子变量语法，预先生成行业虚拟变量
qui tabulate ind_id, generate(ind_d_)
drop ind_d_1

local ctrls  "size bm roa ret6m ep_ttm roe_ttm leverage asset_growth_yoy revenue_yoy tradable_cap_ratio"
local prob10 "q1_prob_score q2_prob_score q3_prob_score q4_prob_score q5_prob_score q6_prob_score q7_prob_score q8_prob_score q9_prob_score q10_prob_score"
local disc10 "q1_score_fill0 q2_score_fill0 q3_score_fill0 q4_score_fill0 q5_score_fill0 q6_score_fill0 q7_score_fill0 q8_score_fill0 q9_score_fill0 q10_score_fill0"

tempfile tmp_csv

* 依次输出 4 张表（每张表写入 Excel 的独立 Sheet）
foreach sheet in Joint10_Continuous Joint10_Discrete Composite_Continuous Composite_Discrete {
    if "`sheet'" == "Joint10_Continuous"   local xvars "`prob10'"
    if "`sheet'" == "Joint10_Discrete"     local xvars "`disc10'"
    if "`sheet'" == "Composite_Continuous" local xvars "mean_prob_score"
    if "`sheet'" == "Composite_Discrete"   local xvars "mean_discrete_score"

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
    * 行业虚拟变量多于期数 T=22 时修正时间序列自由度 T-1=21，确保 esttab 正确标星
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

    local est_opts `"keep(`xvars' `ctrls') b(4) t(2) star(* 0.10 ** 0.05 *** 0.01) mtitles("Time FE" "Ind×Time FE" "FMB (Ind FE)" "Firm+Time FE") noobs scalars("ctrl_fe Controls" "time_fe Time FE" "ind_fe Industry FE" "it_fe Ind×Time FE" "firm_fe Firm FE" "N Observations" "r2_a Adj. R2") sfmt(%9.0fc %9.0fc %9.0fc %9.0fc %9.0fc %9.0fc %9.3f) nogaps"'

    * 控制台打印 + 直接写入 Excel 对应 Sheet
    di as text _n "================ `sheet' ================"
    esttab m1 m2 m3 m4, `est_opts' varwidth(20) modelwidth(13)
    qui esttab m1 m2 m3 m4 using "`tmp_csv'", csv plain par numbers replace `est_opts'

    preserve
        qui import delimited using "`tmp_csv'", varnames(nonames) stringcols(_all) clear
        qui export excel using "`xlsx'", sheet("`sheet'") sheetreplace
    restore
}
