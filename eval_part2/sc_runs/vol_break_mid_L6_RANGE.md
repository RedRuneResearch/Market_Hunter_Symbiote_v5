# Scorecard: vol_break_mid_L6_RANGE

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G6_random_entry, G7_sign_consistency, G4_oos_trade_count.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_mid_L6_RANGE_trades.csv`
- Trades scored: 71 (IS 42, OOS 29)
- Window: 2020-03-31 08:00 UTC -> 2026-09-19 10:30 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 0.427, total PnL -0.6811
- OOS official PF 1.818, total PnL 0.4326
- OOS as-submitted PF 2.082, total PnL 0.5196

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 40.8% holdout, trailing=True |
| G2_walk_forward Walk-forward | **FAIL** | fold 2: n=18 PF=0.466 pnl=-0.2641; fold 3: n=18 PF=0.667 pnl=-0.1432; fold 4: n=17 PF=2.272 pnl=0.3778 |
| G3_oos_profit_factor Out-of-sample profit factor | **PASS** | official PF=1.818, as-submitted PF=2.082 |
| G4_oos_trade_count Out-of-sample trade count | **FAIL** | 29 OOS trades |
| G5_regime Regime robustness | **PASS** | up n=10 PF=2.294 pnl=0.2136; down n=19 PF=1.602 pnl=0.2190 |
| G6_random_entry Beats random entry with the same exits | **FAIL** | strategy PnL=0.4326, p95=0.4710, percentile~=93.4 |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **FAIL** | IS -0.6811, OOS 0.4326 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **PASS** | MC p95 DD=0.052, path DD=0.039, limit=20% |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 40.8% holdout, trailing=True
- Holdout is 29 of 71 trades (41% by count, 33% by calendar span), method=provided_oos_flag, cutoff=2024-07-20 16:00 UTC.

### G2_walk_forward — Walk-forward (FAIL)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: fold 2: n=18 PF=0.466 pnl=-0.2641; fold 3: n=18 PF=0.667 pnl=-0.1432; fold 4: n=17 PF=2.272 pnl=0.3778
- Locked-parameter walk-forward failed on folds 2 (PF 0.466, n=18), 3 (PF 0.667, n=18). A single lucky later window is not enough for live.

### G3_oos_profit_factor — Out-of-sample profit factor (PASS)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=1.818, as-submitted PF=2.082
- Official OOS PF 1.818 on 29 trades (total official PnL 0.4326). As-submitted OOS PF 2.082 (total 0.5196). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (FAIL)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 29 OOS trades
- 29 OOS trades is below the 30-trade floor.

### G5_regime — Regime robustness (PASS)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=10 PF=2.294 pnl=0.2136; down n=19 PF=1.602 pnl=0.2190
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. Both regimes are profitable.

### G6_random_entry — Beats random entry with the same exits (FAIL)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: strategy PnL=0.4326, p95=0.4710, percentile~=93.4
- Strategy official OOS total PnL 0.4326 vs 95th percentile of random-entry trials 0.4710 (median -0.0867, mean -0.0616). Approximately the 93.4th percentile of the null. Same symbol, same hold, same side, same wallet fee overlay (0.0030 RT).

### G7_sign_consistency — In-sample and out-of-sample have the same sign (FAIL)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS -0.6811, OOS 0.4326
- In-sample official PnL is -0.6811 and out-of-sample is 0.4326. A later profitable window after a losing training window is not a pass (this is the Compression Scanner 4h-short pattern). As-submitted (before any wallet overlay) the signs already flipped: IS -0.5551, OOS 0.5196.

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (PASS)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: MC p95 DD=0.052, path DD=0.039, limit=20%
- Observed OOS path DD 0.039 of equity. Monte Carlo 95th percentile DD 0.052 (median 0.033). This 95th percentile is the live kill line.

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

