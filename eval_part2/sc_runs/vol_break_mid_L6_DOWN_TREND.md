# Scorecard: vol_break_mid_L6_DOWN_TREND

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G5_regime, G7_sign_consistency, G9_monte_carlo_dd, G4_oos_trade_count, G6_random_entry.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_mid_L6_DOWN_TREND_trades.csv`
- Trades scored: 4 (IS 2, OOS 2)
- Window: 2021-12-08 01:00 UTC -> 2024-11-08 11:55 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 0.000, total PnL -0.0660
- OOS official PF 2.788, total PnL 0.0590
- OOS as-submitted PF 3.167, total PnL 0.0650

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 50.0% holdout, trailing=True |
| G2_walk_forward Walk-forward | **INCOMPLETE** | 4 trades total, not enough to fill 4 folds |
| G3_oos_profit_factor Out-of-sample profit factor | **PASS** | official PF=2.788, as-submitted PF=3.167 |
| G4_oos_trade_count Out-of-sample trade count | **FAIL** | 2 OOS trades |
| G5_regime Regime robustness | **FAIL** | up n=1 PF=n/a pnl=0.0920; down n=1 PF=0.000 pnl=-0.0330 |
| G6_random_entry Beats random entry with the same exits | **INCOMPLETE** | only 2 OOS trades could be matched to a price series |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **FAIL** | IS -0.0660, OOS 0.0590 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **FAIL** | 2 OOS trades |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 50.0% holdout, trailing=True
- Holdout is 2 of 4 trades (50% by count, 5% by calendar span), method=provided_oos_flag, cutoff=2024-09-10 07:00 UTC.

### G2_walk_forward — Walk-forward (INCOMPLETE)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: 4 trades total, not enough to fill 4 folds
- Need more closed trades before a locked-parameter walk-forward can be scored.

### G3_oos_profit_factor — Out-of-sample profit factor (PASS)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=2.788, as-submitted PF=3.167
- Official OOS PF 2.788 on 2 trades (total official PnL 0.0590). As-submitted OOS PF 3.167 (total 0.0650). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (FAIL)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 2 OOS trades
- 2 OOS trades is below the 30-trade floor.

### G5_regime — Regime robustness (FAIL)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=1 PF=n/a pnl=0.0920; down n=1 PF=0.000 pnl=-0.0330
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. up has only 1 trades; down has only 1 trades

### G6_random_entry — Beats random entry with the same exits (INCOMPLETE)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: only 2 OOS trades could be matched to a price series
- Need at least 10 priced OOS trades for a stable random-entry test.

### G7_sign_consistency — In-sample and out-of-sample have the same sign (FAIL)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS -0.0660, OOS 0.0590
- In-sample official PnL is -0.0660 and out-of-sample is 0.0590. A later profitable window after a losing training window is not a pass (this is the Compression Scanner 4h-short pattern). As-submitted (before any wallet overlay) the signs already flipped: IS -0.0600, OOS 0.0650.

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (FAIL)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: 2 OOS trades
- Need at least 10 OOS trades to estimate a drawdown tail.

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

