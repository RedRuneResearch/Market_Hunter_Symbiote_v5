# Scorecard: bounce_native_floor_L6_RANGE

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G3_oos_profit_factor, G5_regime, G7_sign_consistency, G9_monte_carlo_dd, G4_oos_trade_count, G6_random_entry.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_bounce_native_floor_L6_RANGE_trades.csv`
- Trades scored: 19 (IS 11, OOS 8)
- Window: 2020-02-11 15:00 UTC -> 2026-09-20 17:15 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 0.752, total PnL -0.0654
- OOS official PF 0.929, total PnL -0.0140
- OOS as-submitted PF 1.056, total PnL 0.0100

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 42.1% holdout, trailing=True |
| G2_walk_forward Walk-forward | **INCOMPLETE** | 19 trades total, not enough to fill 4 folds |
| G3_oos_profit_factor Out-of-sample profit factor | **FAIL** | official PF=0.929, as-submitted PF=1.056 |
| G4_oos_trade_count Out-of-sample trade count | **FAIL** | 8 OOS trades |
| G5_regime Regime robustness | **FAIL** | up n=2 PF=2.788 pnl=0.0590; down n=6 PF=0.558 pnl=-0.0730 |
| G6_random_entry Beats random entry with the same exits | **INCOMPLETE** | only 8 OOS trades could be matched to a price series |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **FAIL** | IS -0.0654, OOS -0.0140 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **FAIL** | 8 OOS trades |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 42.1% holdout, trailing=True
- Holdout is 8 of 19 trades (42% by count, 22% by calendar span), method=provided_oos_flag, cutoff=2025-04-09 18:00 UTC.

### G2_walk_forward — Walk-forward (INCOMPLETE)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: 19 trades total, not enough to fill 4 folds
- Need more closed trades before a locked-parameter walk-forward can be scored.

### G3_oos_profit_factor — Out-of-sample profit factor (FAIL)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=0.929, as-submitted PF=1.056
- Official OOS PF 0.929 on 8 trades (total official PnL -0.0140). As-submitted OOS PF 1.056 (total 0.0100). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (FAIL)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 8 OOS trades
- 8 OOS trades is below the 30-trade floor.

### G5_regime — Regime robustness (FAIL)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=2 PF=2.788 pnl=0.0590; down n=6 PF=0.558 pnl=-0.0730
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. up has only 2 trades; down has only 6 trades

### G6_random_entry — Beats random entry with the same exits (INCOMPLETE)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: only 8 OOS trades could be matched to a price series
- Need at least 10 priced OOS trades for a stable random-entry test.

### G7_sign_consistency — In-sample and out-of-sample have the same sign (FAIL)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS -0.0654, OOS -0.0140
- Official PnL is negative in sample (-0.0654) and out of sample (-0.0140). As-submitted (before any wallet overlay) the signs already flipped: IS -0.0324, OOS 0.0100.

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (FAIL)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: 8 OOS trades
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

