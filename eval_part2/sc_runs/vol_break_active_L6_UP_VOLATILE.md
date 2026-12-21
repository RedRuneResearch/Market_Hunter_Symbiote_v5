# Scorecard: vol_break_active_L6_UP_VOLATILE

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G3_oos_profit_factor, G7_sign_consistency, G9_monte_carlo_dd.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_active_L6_UP_VOLATILE_trades.csv`
- Trades scored: 941 (IS 603, OOS 338)
- Window: 2020-02-04 00:00 UTC -> 2026-12-17 20:05 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 0.858, total PnL -2.1542
- OOS official PF 1.191, total PnL 1.4792
- OOS as-submitted PF 1.355, total PnL 2.4932

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 35.9% holdout, trailing=True |
| G2_walk_forward Walk-forward | **FAIL** | fold 2: n=235 PF=0.829 pnl=-1.0102; fold 3: n=235 PF=0.812 pnl=-1.1300; fold 4: n=235 PF=1.262 pnl=1.3782 |
| G3_oos_profit_factor Out-of-sample profit factor | **FAIL** | official PF=1.191, as-submitted PF=1.355 |
| G4_oos_trade_count Out-of-sample trade count | **PASS** | 338 OOS trades |
| G5_regime Regime robustness | **PASS** | up n=236 PF=1.050 pnl=0.2782; down n=102 PF=1.568 pnl=1.2010 |
| G6_random_entry Beats random entry with the same exits | **PASS** | strategy PnL=1.4792, p95=0.3433, percentile~=100.0 |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **FAIL** | IS -2.1542, OOS 1.4792 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **FAIL** | MC p95 DD=0.206, path DD=0.173, limit=20% |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 35.9% holdout, trailing=True
- Holdout is 338 of 941 trades (36% by count, 36% by calendar span), method=provided_oos_flag, cutoff=2024-07-09 10:00 UTC.

### G2_walk_forward — Walk-forward (FAIL)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: fold 2: n=235 PF=0.829 pnl=-1.0102; fold 3: n=235 PF=0.812 pnl=-1.1300; fold 4: n=235 PF=1.262 pnl=1.3782
- Locked-parameter walk-forward failed on folds 2 (PF 0.829, n=235), 3 (PF 0.812, n=235). A single lucky later window is not enough for live.

### G3_oos_profit_factor — Out-of-sample profit factor (FAIL)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=1.191, as-submitted PF=1.355
- Official OOS PF 1.191 on 338 trades (total official PnL 1.4792). As-submitted OOS PF 1.355 (total 2.4932). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (PASS)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 338 OOS trades
- 338 OOS trades meets the live floor of 50.

### G5_regime — Regime robustness (PASS)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=236 PF=1.050 pnl=0.2782; down n=102 PF=1.568 pnl=1.2010
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. Both regimes are profitable.

### G6_random_entry — Beats random entry with the same exits (PASS)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: strategy PnL=1.4792, p95=0.3433, percentile~=100.0
- Strategy official OOS total PnL 1.4792 vs 95th percentile of random-entry trials 0.3433 (median -0.8385, mean -0.8149). Approximately the 100.0th percentile of the null. Same symbol, same hold, same side, same wallet fee overlay (0.0030 RT).

### G7_sign_consistency — In-sample and out-of-sample have the same sign (FAIL)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS -2.1542, OOS 1.4792
- In-sample official PnL is -2.1542 and out-of-sample is 1.4792. A later profitable window after a losing training window is not a pass (this is the Compression Scanner 4h-short pattern). As-submitted (before any wallet overlay) the signs already flipped: IS -0.3452, OOS 2.4932.

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (FAIL)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: MC p95 DD=0.206, path DD=0.173, limit=20%
- Observed OOS path DD 0.173 of equity. Monte Carlo 95th percentile DD 0.206 (median 0.133). This 95th percentile is the live kill line.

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

