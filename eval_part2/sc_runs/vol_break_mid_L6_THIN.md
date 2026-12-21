# Scorecard: vol_break_mid_L6_THIN

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G5_regime, G4_oos_trade_count.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_mid_L6_THIN_trades.csv`
- Trades scored: 28 (IS 14, OOS 14)
- Window: 2020-07-06 22:00 UTC -> 2026-07-29 11:00 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 2.528, total PnL 0.3529
- OOS official PF 4.139, total PnL 0.4608
- OOS as-submitted PF 4.815, total PnL 0.5028

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 50.0% holdout, trailing=True |
| G2_walk_forward Walk-forward | **INCOMPLETE** | 28 trades total, not enough to fill 4 folds |
| G3_oos_profit_factor Out-of-sample profit factor | **PASS** | official PF=4.139, as-submitted PF=4.815 |
| G4_oos_trade_count Out-of-sample trade count | **FAIL** | 14 OOS trades |
| G5_regime Regime robustness | **FAIL** | up n=2 PF=2.788 pnl=0.0590; down n=12 PF=4.531 pnl=0.4018 |
| G6_random_entry Beats random entry with the same exits | **PASS** | strategy PnL=0.4608, p95=0.3951, percentile~=96.2 |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **PASS** | IS 0.3529, OOS 0.4608 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **PASS** | MC p95 DD=0.023, path DD=0.010, limit=20% |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 50.0% holdout, trailing=True
- Holdout is 14 of 28 trades (50% by count, 32% by calendar span), method=provided_oos_flag, cutoff=2024-08-21 05:00 UTC.

### G2_walk_forward — Walk-forward (INCOMPLETE)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: 28 trades total, not enough to fill 4 folds
- Need more closed trades before a locked-parameter walk-forward can be scored.

### G3_oos_profit_factor — Out-of-sample profit factor (PASS)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=4.139, as-submitted PF=4.815
- Official OOS PF 4.139 on 14 trades (total official PnL 0.4608). As-submitted OOS PF 4.815 (total 0.5028). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (FAIL)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 14 OOS trades
- 14 OOS trades is below the 30-trade floor.

### G5_regime — Regime robustness (FAIL)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=2 PF=2.788 pnl=0.0590; down n=12 PF=4.531 pnl=0.4018
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. up has only 2 trades

### G6_random_entry — Beats random entry with the same exits (PASS)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: strategy PnL=0.4608, p95=0.3951, percentile~=96.2
- Strategy official OOS total PnL 0.4608 vs 95th percentile of random-entry trials 0.3951 (median -0.0398, mean 0.0067). Approximately the 96.2th percentile of the null. Same symbol, same hold, same side, same wallet fee overlay (0.0030 RT).

### G7_sign_consistency — In-sample and out-of-sample have the same sign (PASS)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS 0.3529, OOS 0.4608
- Official PnL is positive in both windows (IS 0.3529, OOS 0.4608).

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (PASS)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: MC p95 DD=0.023, path DD=0.010, limit=20%
- Observed OOS path DD 0.010 of equity. Monte Carlo 95th percentile DD 0.023 (median 0.013). This 95th percentile is the live kill line.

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

