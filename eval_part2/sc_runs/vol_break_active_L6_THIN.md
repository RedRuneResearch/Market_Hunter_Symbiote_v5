# Scorecard: vol_break_active_L6_THIN

**Verdict:** CONDITIONAL  
**Promote to:** paper  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

No hard gate failed, but live is blocked by G8_param_stability. Paper is the ceiling until those are cleared.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_active_L6_THIN_trades.csv`
- Trades scored: 654 (IS 368, OOS 286)
- Window: 2020-02-23 04:00 UTC -> 2026-12-14 21:05 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 1.106, total PnL 0.8748
- OOS official PF 1.469, total PnL 2.5890
- OOS as-submitted PF 1.689, total PnL 3.4470

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 43.7% holdout, trailing=True |
| G2_walk_forward Walk-forward | **FAIL** | fold 2: n=164 PF=0.632 pnl=-1.5109; fold 3: n=163 PF=1.349 pnl=1.1751; fold 4: n=163 PF=1.430 pnl=1.3218 |
| G3_oos_profit_factor Out-of-sample profit factor | **PASS** | official PF=1.469, as-submitted PF=1.689 |
| G4_oos_trade_count Out-of-sample trade count | **PASS** | 286 OOS trades |
| G5_regime Regime robustness | **PASS** | up n=66 PF=1.547 pnl=0.7347; down n=220 PF=1.444 pnl=1.8543 |
| G6_random_entry Beats random entry with the same exits | **PASS** | strategy PnL=2.5890, p95=1.5079, percentile~=98.4 |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **PASS** | IS 0.8748, OOS 2.5890 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **PASS** | MC p95 DD=0.130, path DD=0.127, limit=20% |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 43.7% holdout, trailing=True
- Holdout is 286 of 654 trades (44% by count, 36% by calendar span), method=provided_oos_flag, cutoff=2024-07-11 13:00 UTC.

### G2_walk_forward — Walk-forward (FAIL)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: fold 2: n=164 PF=0.632 pnl=-1.5109; fold 3: n=163 PF=1.349 pnl=1.1751; fold 4: n=163 PF=1.430 pnl=1.3218
- Locked-parameter walk-forward failed on folds 2 (PF 0.632, n=164). A single lucky later window is not enough for live.

### G3_oos_profit_factor — Out-of-sample profit factor (PASS)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=1.469, as-submitted PF=1.689
- Official OOS PF 1.469 on 286 trades (total official PnL 2.5890). As-submitted OOS PF 1.689 (total 3.4470). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (PASS)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 286 OOS trades
- 286 OOS trades meets the live floor of 50.

### G5_regime — Regime robustness (PASS)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=66 PF=1.547 pnl=0.7347; down n=220 PF=1.444 pnl=1.8543
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. Both regimes are profitable.

### G6_random_entry — Beats random entry with the same exits (PASS)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: strategy PnL=2.5890, p95=1.5079, percentile~=98.4
- Strategy official OOS total PnL 2.5890 vs 95th percentile of random-entry trials 1.5079 (median -0.4348, mean -0.4128). Approximately the 98.4th percentile of the null. Same symbol, same hold, same side, same wallet fee overlay (0.0030 RT).

### G7_sign_consistency — In-sample and out-of-sample have the same sign (PASS)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS 0.8748, OOS 2.5890
- Official PnL is positive in both windows (IS 0.8748, OOS 2.5890).

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (PASS)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: MC p95 DD=0.130, path DD=0.127, limit=20%
- Observed OOS path DD 0.127 of equity. Monte Carlo 95th percentile DD 0.130 (median 0.086). This 95th percentile is the live kill line.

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

