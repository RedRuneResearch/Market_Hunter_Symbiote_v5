# Scorecard: vol_break_active_L6_DOWN_TREND

**Verdict:** FAIL  
**Promote to:** none  
**Run at:** 2026-12-20 01:23 PM PT (America/Los_Angeles)  

Hard gates failed or required inputs are missing: G3_oos_profit_factor, G5_regime, G6_random_entry, G7_sign_consistency.

These numbers are model output, not financial advice. Red holds capital authority.

## Setup
- Trades: `/workspace/quant/symbiote_v5_patched/eval_part2/sc_runs/_vol_break_active_L6_DOWN_TREND_trades.csv`
- Trades scored: 305 (IS 169, OOS 136)
- Window: 2020-02-21 13:00 UTC -> 2026-12-15 20:00 UTC
- Costs: asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT
- Regime: `/workspace/quant/regime_tests/sol_regime_ext.csv`
- Prices: `/workspace/quant/regime_long/prices_1h`

## Official metrics
- IS official PF 0.882, total PnL -0.4729
- OOS official PF 1.035, total PnL 0.1069
- OOS as-submitted PF 1.185, total PnL 0.5149

## Gates

| Gate | Status | Observed |
|------|--------|----------|
| G1_holdout Chronological holdout | **PASS** | 44.6% holdout, trailing=True |
| G2_walk_forward Walk-forward | **FAIL** | fold 2: n=76 PF=0.622 pnl=-0.7168; fold 3: n=76 PF=1.040 pnl=0.0675; fold 4: n=76 PF=0.998 pnl=-0.0038 |
| G3_oos_profit_factor Out-of-sample profit factor | **FAIL** | official PF=1.035, as-submitted PF=1.185 |
| G4_oos_trade_count Out-of-sample trade count | **PASS** | 136 OOS trades |
| G5_regime Regime robustness | **FAIL** | up n=56 PF=0.751 pnl=-0.3331; down n=80 PF=1.255 pnl=0.4401 |
| G6_random_entry Beats random entry with the same exits | **FAIL** | strategy PnL=0.1069, p95=0.9497, percentile~=72.4 |
| G7_sign_consistency In-sample and out-of-sample have the same sign | **FAIL** | IS -0.4729, OOS 0.1069 |
| G8_param_stability Parameter stability (+/-20%) | **INCOMPLETE** | no params column on the trade list |
| G9_monte_carlo_dd Monte Carlo drawdown | **PASS** | MC p95 DD=0.164, path DD=0.119, limit=20% |
| G10_paper_shadow Paper / shadow before small live | **NOT_RUN** | no paper journal provided (paper/shadow cannot be run from a backtest) |

### G1_holdout — Chronological holdout (PASS)

- Threshold: trailing block, >= 30% of data
- Observed: 44.6% holdout, trailing=True
- Holdout is 136 of 305 trades (45% by count, 35% by calendar span), method=provided_oos_flag, cutoff=2024-07-26 01:00 UTC.

### G2_walk_forward — Walk-forward (FAIL)

- Threshold: 4 folds, >=3 test folds with >=10 trades, PF >= 1.0
- Observed: fold 2: n=76 PF=0.622 pnl=-0.7168; fold 3: n=76 PF=1.040 pnl=0.0675; fold 4: n=76 PF=0.998 pnl=-0.0038
- Locked-parameter walk-forward failed on folds 2 (PF 0.622, n=76), 4 (PF 0.998, n=76). A single lucky later window is not enough for live.

### G3_oos_profit_factor — Out-of-sample profit factor (FAIL)

- Threshold: OOS PF >= 1.3 after realistic wallet costs
- Observed: official PF=1.035, as-submitted PF=1.185
- Official OOS PF 1.035 on 136 trades (total official PnL 0.1069). As-submitted OOS PF 1.185 (total 0.5149). Official PnL = submitted PnL minus the per-trade asset-class round-trip cost. asset class major: 0.10% fee + 0.05% slip per side = 0.30% round trip; already costed 0.00% RT

### G4_oos_trade_count — Out-of-sample trade count (PASS)

- Threshold: >=50 live, 30-49 paper only, <30 fail
- Observed: 136 OOS trades
- 136 OOS trades meets the live floor of 50.

### G5_regime — Regime robustness (FAIL)

- Threshold: OOS PF >= 1.0 and PnL > 0 in both regimes, >=10 trades each
- Observed: up n=56 PF=0.751 pnl=-0.3331; down n=80 PF=1.255 pnl=0.4401
- Needs a profit in both SOL>=EMA200 and SOL<EMA200. up PF=0.751 pnl=-0.3331

### G6_random_entry — Beats random entry with the same exits (FAIL)

- Threshold: OOS total net PnL >= 95th percentile of 500 random-entry / same-hold trials
- Observed: strategy PnL=0.1069, p95=0.9497, percentile~=72.4
- Strategy official OOS total PnL 0.1069 vs 95th percentile of random-entry trials 0.9497 (median -0.3187, mean -0.2880). Approximately the 72.4th percentile of the null. Same symbol, same hold, same side, same wallet fee overlay (0.0030 RT).

### G7_sign_consistency — In-sample and out-of-sample have the same sign (FAIL)

- Threshold: official total net PnL > 0 in sample AND > 0 out of sample
- Observed: IS -0.4729, OOS 0.1069
- In-sample official PnL is -0.4729 and out-of-sample is 0.1069. A later profitable window after a losing training window is not a pass (this is the Compression Scanner 4h-short pattern).

### G8_param_stability — Parameter stability (+/-20%) (INCOMPLETE)

- Threshold: every neighbor within +/-20% has OOS PnL > 0 and OOS PF >= 1.0
- Observed: no params column on the trade list
- Supply a grid of nearby parameter results (same file or --neighbors) to test stability.

### G9_monte_carlo_dd — Monte Carlo drawdown (PASS)

- Threshold: 1000 shuffled OOS paths, 95th percentile max DD <= 20% of starting equity
- Observed: MC p95 DD=0.164, path DD=0.119, limit=20%
- Observed OOS path DD 0.119 of equity. Monte Carlo 95th percentile DD 0.164 (median 0.112). This 95th percentile is the live kill line.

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

