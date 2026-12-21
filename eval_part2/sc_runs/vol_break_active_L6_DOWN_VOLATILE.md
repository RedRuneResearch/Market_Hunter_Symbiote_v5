# Scorecard: vol_break_active_L6_DOWN_VOLATILE

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G3_oos_profit_factor, G5_regime, G6_random_entry, G7_sign_consistency, G9_monte_carlo_dd.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_active_L6_DOWN_VOLATILE_trades.csv`
- Trades scored: 274 (IS 165, OOS 109)
- Window: 2020-02-18 05:00 UTC -> 2026-12-12 03:50 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 0.560, total PnL -1.8807
- OOS official PF 0.800, total PnL -0.5422
- OOS as-submitted PF 0.913, total PnL -0.2152

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 39.8% holdout, trailing=True |
| G2_walk_forward Walk-forward | **FAIL** | fold 2: n=69 PF=0.572 pnl=-0.7360; fold 3: n=68 PF=0.945 pnl=-0.0879; fold 4: n=68 PF=0.579 pnl=-0.7638 |
| G3_oos_profit_factor Out-of-sample profit factor | **FAIL** | official PF=0.800, as-submitted PF=0.913 |
| G4_oos_trade_count Out-of-sample trade count | **PASS** | 109 OOS trades |
| G5_regime Regime robustness | **FAIL** | up n=46 PF=0.884 pnl=-0.1302; down n=63 PF=0.740 pnl=-0.4120 |
| G6_random_entry Beats random entry with the same exits | **FAIL** | strategy PnL=-0.5422, p95=0.7263, percentile~=24.6 |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **FAIL** | IS -1.8807, OOS -0.5422 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **FAIL** | MC p95 DD=0.203, path DD=0.183, limit=20% |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 39.8% holdout, trailing=True
- Holdout is 109 of 274 trades (40% by count, 36% by calendar span), method=provided_oos_flag, cutoff=2024-07-06 01:00 UTC.

### G2_walk_forward — Walk-forward (FAIL)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: fold 2: n=69 PF=0.572 pnl=-0.7360; fold 3: n=68 PF=0.945 pnl=-0.0879; fold 4: n=68 PF=0.579 pnl=-0.7638
- Locked-parameter walk-forward failed on folds 2 (PF 0.572, n=69), 3 (PF 0.945, n=68), 4 (PF 0.579, n=68). A single lucky later window is not enough for live.

### G3_oos_profit_factor — Out-of-sample profit factor (FAIL)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=0.800, as-submitted PF=0.913
- Official OOS PF 0.800 on 109 trades (total official PnL -0.5422). As-submitted OOS PF 0.913 (total -0.2152). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (PASS)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 109 OOS trades
- 109 OOS trades meets the live floor of 50.

### G5_regime — Regime robustness (FAIL)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=46 PF=0.884 pnl=-0.1302; down n=63 PF=0.740 pnl=-0.4120
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. up PF=0.884 pnl=-0.1302; down PF=0.740 pnl=-0.4120

### G6_random_entry — Beats random entry with the same exits (FAIL)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: strategy PnL=-0.5422, p95=0.7263, percentile~=24.6
- Strategy official OOS total PnL -0.5422 vs 95th percentile of random-entry trials 0.7263 (median -0.1679, mean -0.1712). Approximately the 24.6th percentile of the null. Same symbol, same hold, same side, same wallet fee overlay (0.0030 RT).

### G7_sign_consistency — In-sample and out-of-sample have the same sign (FAIL)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS -1.8807, OOS -0.5422
- Official PnL is negative in sample (-1.8807) and out of sample (-0.5422).

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (FAIL)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: MC p95 DD=0.203, path DD=0.183, limit=20%
- Observed OOS path DD 0.183 of equity. Monte Carlo 95th percentile DD 0.203 (median 0.153). This 95th percentile is the live kill line.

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

