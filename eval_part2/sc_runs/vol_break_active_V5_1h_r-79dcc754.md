# Scorecard: vol_break_active_V5_1h_r-79dcc754

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G3_oos_profit_factor, G5_regime, G6_random_entry, G7_sign_consistency.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_active_V5_1h_r-79dcc754_trades.csv`
- Trades scored: 112 (IS 49, OOS 63)
- Window: 2020-01-14 15:00 UTC -> 2026-12-17 20:05 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 1.671, total PnL 0.6281
- OOS official PF 0.778, total PnL -0.3272
- OOS as-submitted PF 0.897, total PnL -0.1382

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 56.2% holdout, trailing=True |
| G2_walk_forward Walk-forward | **FAIL** | fold 2: n=28 PF=1.198 pnl=0.1167; fold 3: n=28 PF=0.962 pnl=-0.0231; fold 4: n=28 PF=0.447 pnl=-0.4016 |
| G3_oos_profit_factor Out-of-sample profit factor | **FAIL** | official PF=0.778, as-submitted PF=0.897 |
| G4_oos_trade_count Out-of-sample trade count | **PASS** | 63 OOS trades |
| G5_regime Regime robustness | **FAIL** | up n=22 PF=1.071 pnl=0.0364; down n=41 PF=0.620 pnl=-0.3636 |
| G6_random_entry Beats random entry with the same exits | **FAIL** | strategy PnL=-0.3272, p95=0.7069, percentile~=30.4 |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **FAIL** | IS 0.6281, OOS -0.3272 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **PASS** | MC p95 DD=0.142, path DD=0.127, limit=20% |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 56.2% holdout, trailing=True
- Holdout is 63 of 112 trades (56% by count, 35% by calendar span), method=provided_oos_flag, cutoff=2024-07-13 04:00 UTC.

### G2_walk_forward — Walk-forward (FAIL)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: fold 2: n=28 PF=1.198 pnl=0.1167; fold 3: n=28 PF=0.962 pnl=-0.0231; fold 4: n=28 PF=0.447 pnl=-0.4016
- Locked-parameter walk-forward failed on folds 3 (PF 0.962, n=28), 4 (PF 0.447, n=28). A single lucky later window is not enough for live.

### G3_oos_profit_factor — Out-of-sample profit factor (FAIL)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=0.778, as-submitted PF=0.897
- Official OOS PF 0.778 on 63 trades (total official PnL -0.3272). As-submitted OOS PF 0.897 (total -0.1382). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (PASS)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 63 OOS trades
- 63 OOS trades meets the live floor of 50.

### G5_regime — Regime robustness (FAIL)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=22 PF=1.071 pnl=0.0364; down n=41 PF=0.620 pnl=-0.3636
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. down PF=0.620 pnl=-0.3636

### G6_random_entry — Beats random entry with the same exits (FAIL)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: strategy PnL=-0.3272, p95=0.7069, percentile~=30.4
- Strategy official OOS total PnL -0.3272 vs 95th percentile of random-entry trials 0.7069 (median -0.1245, mean -0.1052). Approximately the 30.4th percentile of the null. Same symbol, same hold, same side, same wallet fee overlay (0.0030 RT).

### G7_sign_consistency — In-sample and out-of-sample have the same sign (FAIL)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS 0.6281, OOS -0.3272
- In-sample official PnL is 0.6281 but out-of-sample is -0.3272. The edge did not travel forward.

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (PASS)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: MC p95 DD=0.142, path DD=0.127, limit=20%
- Observed OOS path DD 0.127 of equity. Monte Carlo 95th percentile DD 0.142 (median 0.104). This 95th percentile is the live kill line.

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

