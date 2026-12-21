# Scorecard: vol_break_active_V5_1h_r-5c0147b5

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G3_oos_profit_factor, G5_regime, G6_random_entry, G7_sign_consistency.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_active_V5_1h_r-5c0147b5_trades.csv`
- Trades scored: 160 (IS 102, OOS 58)
- Window: 2020-01-17 03:00 UTC -> 2026-12-10 01:50 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 1.108, total PnL 0.2590
- OOS official PF 0.967, total PnL -0.0459
- OOS as-submitted PF 1.102, total PnL 0.1281

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 36.2% holdout, trailing=True |
| G2_walk_forward Walk-forward | **FAIL** | fold 2: n=40 PF=0.929 pnl=-0.0700; fold 3: n=40 PF=0.884 pnl=-0.1151; fold 4: n=40 PF=1.245 pnl=0.2182 |
| G3_oos_profit_factor Out-of-sample profit factor | **FAIL** | official PF=0.967, as-submitted PF=1.102 |
| G4_oos_trade_count Out-of-sample trade count | **PASS** | 58 OOS trades |
| G5_regime Regime robustness | **FAIL** | up n=24 PF=0.707 pnl=-0.1739; down n=34 PF=1.162 pnl=0.1280 |
| G6_random_entry Beats random entry with the same exits | **FAIL** | strategy PnL=-0.0459, p95=0.7050, percentile~=56.6 |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **FAIL** | IS 0.2590, OOS -0.0459 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **PASS** | MC p95 DD=0.119, path DD=0.064, limit=20% |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 36.2% holdout, trailing=True
- Holdout is 58 of 160 trades (36% by count, 34% by calendar span), method=provided_oos_flag, cutoff=2024-08-08 17:00 UTC.

### G2_walk_forward — Walk-forward (FAIL)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: fold 2: n=40 PF=0.929 pnl=-0.0700; fold 3: n=40 PF=0.884 pnl=-0.1151; fold 4: n=40 PF=1.245 pnl=0.2182
- Locked-parameter walk-forward failed on folds 2 (PF 0.929, n=40), 3 (PF 0.884, n=40). A single lucky later window is not enough for live.

### G3_oos_profit_factor — Out-of-sample profit factor (FAIL)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=0.967, as-submitted PF=1.102
- Official OOS PF 0.967 on 58 trades (total official PnL -0.0459). As-submitted OOS PF 1.102 (total 0.1281). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (PASS)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 58 OOS trades
- 58 OOS trades meets the live floor of 50.

### G5_regime — Regime robustness (FAIL)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=24 PF=0.707 pnl=-0.1739; down n=34 PF=1.162 pnl=0.1280
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. up PF=0.707 pnl=-0.1739

### G6_random_entry — Beats random entry with the same exits (FAIL)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: strategy PnL=-0.0459, p95=0.7050, percentile~=56.6
- Strategy official OOS total PnL -0.0459 vs 95th percentile of random-entry trials 0.7050 (median -0.1352, mean -0.0962). Approximately the 56.6th percentile of the null. Same symbol, same hold, same side, same wallet fee overlay (0.0030 RT).

### G7_sign_consistency — In-sample and out-of-sample have the same sign (FAIL)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS 0.2590, OOS -0.0459
- In-sample official PnL is 0.2590 but out-of-sample is -0.0459. The edge did not travel forward.

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (PASS)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: MC p95 DD=0.119, path DD=0.064, limit=20%
- Observed OOS path DD 0.064 of equity. Monte Carlo 95th percentile DD 0.119 (median 0.080). This 95th percentile is the live kill line.

### G10_paper_shadow — Paper / shadow before small live (NOT_RUN)

- Threshold: >=30 paper trades or 14 days (whichever last); mean slip within 0.50% of assumption; paper PF >= 1.0 and (>= 1.3 or within 20% relative of backtest OOS PF)
- Observed: no paper journal provided (paper/shadow cannot be run from a backtest)
- NOT_RUN by construction: G10 needs a real paper/shadow journal of the exact version. G1-G9 must pass (or be accepted as paper-conditional) and then a paper journal must be scored before small live. This blocks small live and scale.

## Roles

- ANALYST ran this file and does not promote.
- HEAD approves or rejects the next stage.
- TRADER only trades a version that has been promoted.
- Red holds capital authority.

## Demotion reminder

- Kill if live drawdown exceeds the Monte Carlo 95th percentile from this report.
- Kill if live PF < 1.0 over 30 closed live trades.
- Suspend if realized costs run at 2x the approved assumption on 10 consecutive fills.
- Kill a regime-only version that trades outside its declared regime.

