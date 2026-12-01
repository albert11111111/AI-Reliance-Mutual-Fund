*===============================================================================
* 顶刊（JF/JFE/RFS）标准股价预测回归脚本：使用 reghdfe + Fama-MacBeth(newey)
* 样本：20150630—20251231（22个半年度截面），剔除金融业（is_financial == 0），不缩尾
* 说明：输出完整系数、双维聚类/NW t值、精确观测数 N 与 Adj. R² / Avg. R²，
*       供顶刊格式回归表直接引用。
*===============================================================================

clear all
set more off

local base_dir "04_公司文本指标/检验_20150630文本指标预测收益/结果"
local dta_file "`base_dir'/stock_text_panel_2015_2025.dta"

use "`dta_file'", clear
keep if is_financial == 0

local ctrls_all "size bm roa ret6m ep_ttm roe_ttm leverage asset_growth_yoy revenue_yoy tradable_cap_ratio"
local prob10 "q1_prob_score q2_prob_score q3_prob_score q4_prob_score q5_prob_score q6_prob_score q7_prob_score q8_prob_score q9_prob_score q10_prob_score"
local disc10 "q1_score_fill0 q2_score_fill0 q3_score_fill0 q4_score_fill0 q5_score_fill0 q6_score_fill0 q7_score_fill0 q8_score_fill0 q9_score_fill0 q10_score_fill0"

tempfile nonfin
save "`nonfin'", replace

tempname pf
tempfile res_jf
postfile `pf' str16 block str8 family str20 spec str24 indicator long N int T double r2_val coef se t_stat using "`res_jf'", replace

*-------------------------------------------------------------------------------
* 一、十项指标联合入模（连续 prob10 & 离散置零 disc10），控制全财务 10 项（不缩尾、剔除金融业）
*-------------------------------------------------------------------------------
foreach fam in prob disc {
    if "`fam'" == "prob" {
        local x10 "`prob10'"
    }
    else {
        local x10 "`disc10'"
    }

    * (1) Panel_TimeFE: reghdfe + 公司与时间双维聚类
    use "`nonfin'", clear
    qui reghdfe ret6m_fwd `x10' `ctrls_all', absorb(period_id) vce(cluster stock_id period_id)
    local N_obs = e(N)
    local r2a = e(r2_a)
    foreach v of local x10 {
        post `pf' ("joint10") ("`fam'") ("Panel_TimeFE") ("`v'") (`N_obs') (22) (`r2a') (_b[`v']) (_se[`v']) (_b[`v']/_se[`v'])
    }

    * (2) Panel_IndTimeFE（面板基准）: reghdfe 吸收 行业×时间 FE + 双维聚类
    use "`nonfin'", clear
    qui reghdfe ret6m_fwd `x10' `ctrls_all', absorb(ind_time_id) vce(cluster stock_id period_id)
    local N_obs = e(N)
    local r2a = e(r2_a)
    foreach v of local x10 {
        post `pf' ("joint10") ("`fam'") ("Panel_IndTimeFE") ("`v'") (`N_obs') (22) (`r2a') (_b[`v']) (_se[`v']) (_b[`v']/_se[`v'])
    }

    * (3) FMB_IndFE_NW2（资产定价基准）: 逐期含行业 FE 的 Fama-MacBeth + Newey-West(2)
    use "`nonfin'", clear
    qui keep if !missing(ret6m_fwd, ind_id)
    foreach cv of local ctrls_all {
        qui keep if !missing(`cv')
    }
    qui count
    local tot_n = r(N)
    qui statsby _b, by(period_id) clear: areg ret6m_fwd `x10' `ctrls_all', absorb(ind_id)
    qui tsset period_id
    tempfile fmb_b
    qui save "`fmb_b'", replace
    use "`nonfin'", clear
    qui keep if !missing(ret6m_fwd, ind_id)
    foreach cv of local ctrls_all {
        qui keep if !missing(`cv')
    }
    local r2_sum = 0
    forvalues p = 1/22 {
        qui areg ret6m_fwd `x10' `ctrls_all' if period_id == `p', absorb(ind_id)
        local r2_sum = `r2_sum' + e(r2_a)
    }
    local avg_r2 = `r2_sum' / 22
    use "`fmb_b'", clear
    qui tsset period_id
    foreach v of local x10 {
        qui newey _b_`v', lag(2)
        post `pf' ("joint10") ("`fam'") ("FMB_IndFE_NW2") ("`v'") (`tot_n') (22) (`avg_r2') (_b[_cons]) (_se[_cons]) (_b[_cons]/_se[_cons])
    }

    * (4) Panel_FirmTimeFE（稳健性参考）: reghdfe 吸收 公司 + 时间双向 FE + 双维聚类
    use "`nonfin'", clear
    qui reghdfe ret6m_fwd `x10' `ctrls_all', absorb(stock_id period_id) vce(cluster stock_id period_id)
    local N_obs = e(N)
    local r2a = e(r2_a)
    foreach v of local x10 {
        post `pf' ("joint10") ("`fam'") ("Panel_FirmTimeFE") ("`v'") (`N_obs') (22) (`r2a') (_b[`v']) (_se[`v']) (_b[`v']/_se[`v'])
    }
}

*-------------------------------------------------------------------------------
* 二、综合均值指标（mean_prob_score & mean_discrete_score）四套标准设定
*-------------------------------------------------------------------------------
foreach comp in mean_prob_score mean_discrete_score {
    local fam = cond("`comp'" == "mean_prob_score", "prob", "disc")

    use "`nonfin'", clear
    qui reghdfe ret6m_fwd `comp' `ctrls_all', absorb(period_id) vce(cluster stock_id period_id)
    post `pf' ("composite") ("`fam'") ("Panel_TimeFE") ("`comp'") (e(N)) (22) (e(r2_a)) (_b[`comp']) (_se[`comp']) (_b[`comp']/_se[`comp'])

    use "`nonfin'", clear
    qui reghdfe ret6m_fwd `comp' `ctrls_all', absorb(ind_time_id) vce(cluster stock_id period_id)
    post `pf' ("composite") ("`fam'") ("Panel_IndTimeFE") ("`comp'") (e(N)) (22) (e(r2_a)) (_b[`comp']) (_se[`comp']) (_b[`comp']/_se[`comp'])

    use "`nonfin'", clear
    qui keep if !missing(ret6m_fwd, `comp', ind_id)
    foreach cv of local ctrls_all {
        qui keep if !missing(`cv')
    }
    qui count
    local tot_n = r(N)
    qui statsby b_x=_b[`comp'] r2=(e(r2_a)), by(period_id) clear: areg ret6m_fwd `comp' `ctrls_all', absorb(ind_id)
    qui tsset period_id
    qui summarize r2
    local avg_r2 = r(mean)
    qui newey b_x, lag(2)
    post `pf' ("composite") ("`fam'") ("FMB_IndFE_NW2") ("`comp'") (`tot_n') (22) (`avg_r2') (_b[_cons]) (_se[_cons]) (_b[_cons]/_se[_cons])

    use "`nonfin'", clear
    qui reghdfe ret6m_fwd `comp' `ctrls_all', absorb(stock_id period_id) vce(cluster stock_id period_id)
    post `pf' ("composite") ("`fam'") ("Panel_FirmTimeFE") ("`comp'") (e(N)) (22) (e(r2_a)) (_b[`comp']) (_se[`comp']) (_b[`comp']/_se[`comp'])
}

postclose `pf'

use "`res_jf'", clear
export delimited using "`base_dir'/stata_reghdfe_jf_tables.csv", replace
display "REGHDFE_JF_DONE"
