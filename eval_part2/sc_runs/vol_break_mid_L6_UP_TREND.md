# Scorecard: vol_break_mid_L6_UP_TREND

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G7_sign_consistency.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_mid_L6_UP_TREND_trades.csv`
- Trades scored: 415 (IS 263, OOS 152)
- Window: 2020-02-06 13:00 UTC -> 2026-12-17 20:05 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 0.878, total PnL -0.7743
- OOS official PF 1.367, total PnL 1.1576
- OOS as-submitted PF 1.563, total PnL 1.6136

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 36.6% holdout, trailing=True |
| G2_walk_forward Walk-forward | **FAIL** | fold 2: n=104 PF=0.570 pnl=-1.1990; fold 3: n=104 PF=1.326 pnl=0.7048; fold 4: n=103 PF=1.497 pnl=1.0203 |
| G3_oos_profit_factor Out-of-sample profit factor | **PASS** | official PF=1.367, as-submitted PF=1.563 |
| G4_oos_trade_count Out-of-sample trade count | **PASS** | 152 OOS trades |
| G5_regime Regime robustness | **PASS** | up n=79 PF=1.054 pnl=0.0973; down n=73 PF=1.784 pnl=1.0603 |
| G6_random_entry Beats random entry with the same exits | **PASS** | strategy PnL=1.1576, p95=0.8331, percentile~=98.4 |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **FAIL** | IS -0.7743, OOS 1.1576 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **PASS** | MC p95 DD=0.125, path DD=0.085, limit=20% |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 36.6% holdout, trailing=True
- Holdout is 152 of 415 trades (37% by count, 35% by calendar span), method=provided_oos_flag, cutoff=2024-07-13 03:00 UTC.

### G2_walk_forward — Walk-forward (FAIL)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: fold 2: n=104 PF=0.570 pnl=-1.1990; fold 3: n=104 PF=1.326 pnl=0.7048; fold 4: n=103 PF=1.497 pnl=1.0203
- Locked-parameter walk-forward failed on folds 2 (PF 0.570, n=104). A single lucky later window is not enough for live.

### G3_oos_profit_factor — Out-of-sample profit factor (PASS)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=1.367, as-submitted PF=1.563
- Official OOS PF 1.367 on 152 trades (total official PnL 1.1576). As-submitted OOS PF 1.563 (total 1.6136). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (PASS)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 152 OOS trades
- 152 OOS trades meets the live floor of 50.

### G5_regime — Regime robustness (PASS)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=79 PF=1.054 pnl=0.0973; down n=73 PF=1.784 pnl=1.0603
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. Both regimes are profitable.

### G6_random_entry — Beats random entry with the same exits (PASS)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: strategy PnL=1.1576, p95=0.8331, percentile~=98.4
- Strategy official OOS total PnL 1.1576 vs 95th percentile of random-entry trials 0.8331 (median -0.2961, mean -0.2638). Approximately the 98.4th percentile of the null. Same symbol, same hold, same side, same wallet fee overlay (0.0030 RT).

### G7_sign_consistency — In-sample and out-of-sample have the same sign (FAIL)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS -0.7743, OOS 1.1576
- In-sample official PnL is -0.7743 and out-of-sample is 1.1576. A later profitable window after a losing training window is not a pass (this is the Compression Scanner 4h-short pattern).

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (PASS)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: MC p95 DD=0.125, path DD=0.085, limit=20%
- Observed OOS path DD 0.085 of equity. Monte Carlo 95th percentile DD 0.125 (median 0.081). This 95th percentile is the live kill line.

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

