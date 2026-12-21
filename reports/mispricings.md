# Market Hunter -- Mispricing & Regime Scan Report

- **Generated (UTC):** 2026-12-21T10:50:51Z
- **Split boundary:** IS `< 2024-07-01 UTC` | OOS `>= 2024-07-01 UTC` (strictly untouched for tuning; straddling trades excluded)
- **Total trials logged:** 98 (`trials.csv`) | **IS Survivors:** 35 | **OOS Confirmed:** 7 | **Dead Ends Dropped:** 63
- **Multiple-testing bar (Harvey-Liu-Zhu / Bonferroni for 98 trials):** canonical `t > 3.00`, Bonferroni-adjusted `t >= 3.48` (passed by **4** OOS-confirmed candidate-regime pairs)
- **Mode:** Offline research ONLY. No live trading, no wallets, no API keys.

## 1. Data Coverage & Provenance

- **Symbols:** 22 Binance top-25 majors (`SHIB` mapped to `1000SHIBUSDT` with `1000.0` price scale)
- **Spot 1h bars:** 1,122,494 (resampled from `/workspace/quant/regime_long/data5m/*.npy`, 2020-01-01 to 2026-12-17 UTC)
- **UM Futures 1h perp bars:** 1,102,660 (`https://data.binance.vision/data/futures/um/monthly/klines/...` + Dec 2026 daily zips)
- **UM Futures funding events:** 140,571 (`https://data.binance.vision/data/futures/um/monthly/fundingRate/...`, 2020-01-01 to 2026-11-30 UTC)

## 2. Ranked Shortlist of Surviving Mispricings

| Rank | Candidate | Family | Regime | IS n | IS Gross | Cost | IS Net | IS PF | IS t | OOS n | OOS Net | OOS PF | OOS t | HLZ? | Verdict |
|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| 1 | `fb_carry_pos_168h` | `funding_basis` | `ALL` | 857 | +1.050% | 0.30% | +0.750% | 29.52 | +25.11 | 49 | +0.191% | 8.67 | +5.14 | YES | **SURVIVED_OOS_CONFIRMED** |
| 2 | `fb_carry_pos_168h` | `funding_basis` | `UP_VOLATILE` | 191 | +1.110% | 0.30% | +0.810% | 97.94 | +12.24 | 35 | +0.199% | 13.79 | +4.61 | YES | **SURVIVED_OOS_CONFIRMED** |
| 3 | `mom_ts_1d_donch20_long` | `momentum_4h_1d` | `ALL` | 566 | +8.089% | 0.30% | +7.789% | 2.34 | +5.93 | 356 | +3.500% | 1.62 | +2.57 | YES | **SURVIVED_OOS_CONFIRMED** |
| 4 | `mom_ts_1d_donch20_long` | `momentum_4h_1d` | `UP_VOLATILE` | 229 | +10.655% | 0.30% | +10.355% | 2.72 | +4.15 | 138 | +7.382% | 2.22 | +2.60 | YES | **SURVIVED_OOS_CONFIRMED** |
| 5 | `volexp_4h_flush_snapback` | `volatility_expansion` | `ALL` | 286 | +2.283% | 0.30% | +1.983% | 1.67 | +3.05 | 151 | +4.899% | 4.21 | +6.58 | NO | **SURVIVED_OOS_CONFIRMED** |
| 6 | `mom_ts_4h_7d_trend_long` | `momentum_4h_1d` | `UP_VOLATILE` | 854 | +1.889% | 0.30% | +1.589% | 1.39 | +2.97 | 458 | +1.899% | 1.54 | +2.87 | NO | **SURVIVED_OOS_CONFIRMED** |
| 7 | `mom_xs_7d_top3_long` | `momentum_4h_1d` | `ALL` | 229 | +3.112% | 0.16% | +2.955% | 1.75 | +2.75 | 128 | +2.574% | 1.90 | +2.31 | NO | **SURVIVED_OOS_CONFIRMED** |
| 8 | `mom_ts_4h_7d_trend_long` | `momentum_4h_1d` | `ALL` | 3954 | +1.446% | 0.30% | +1.146% | 1.36 | +5.90 | 2124 | +0.259% | 1.08 | +1.20 | IS_ONLY | **SURVIVED_OOS_POSITIVE_WEAK** |
| 9 | `fb_squeeze_short_bounce_24h` | `funding_basis` | `ALL` | 1473 | +1.160% | 0.20% | +0.960% | 1.52 | +4.93 | 543 | +0.352% | 1.22 | +1.43 | IS_ONLY | **SURVIVED_OOS_POSITIVE_WEAK** |
| 10 | `fb_squeeze_short_bounce_24h` | `funding_basis` | `DOWN_VOLATILE` | 376 | +1.959% | 0.20% | +1.759% | 1.70 | +3.54 | 119 | +0.655% | 1.38 | +1.14 | IS_ONLY | **SURVIVED_OOS_POSITIVE_WEAK** |
| 11 | `fb_basis_disc_snap_24h` | `funding_basis` | `DOWN_VOLATILE` | 192 | +0.693% | 0.30% | +0.393% | 4.01 | +3.14 | 35 | +0.016% | 1.16 | +0.26 | NO | **SURVIVED_OOS_POSITIVE_WEAK** |
| 12 | `mom_ts_1d_donch20_long` | `momentum_4h_1d` | `RANGE` | 47 | +17.816% | 0.30% | +17.516% | 5.38 | +3.08 | 18 | +1.018% | 1.25 | +0.36 | NO | **SURVIVED_OOS_POSITIVE_WEAK** |
| 13 | `mom_ts_1d_donch20_long` | `momentum_4h_1d` | `UP_TREND` | 280 | +4.356% | 0.30% | +4.056% | 1.67 | +2.99 | 193 | +1.243% | 1.22 | +0.87 | NO | **SURVIVED_OOS_POSITIVE_WEAK** |
| 14 | `fb_basis_disc_snap_24h` | `funding_basis` | `UP_VOLATILE` | 116 | +0.792% | 0.30% | +0.492% | 8.28 | +2.83 | 26 | +0.102% | 3.33 | +2.42 | NO | **SURVIVED_OOS_POSITIVE_WEAK** |
| 15 | `volexp_4h_squeeze_break` | `volatility_expansion` | `UP_TREND` | 131 | +1.967% | 0.30% | +1.667% | 1.89 | +2.50 | 69 | +0.982% | 1.90 | +1.79 | NO | **SURVIVED_OOS_POSITIVE_WEAK** |
| 16 | `volexp_4h_squeeze_break` | `volatility_expansion` | `ALL` | 581 | +1.020% | 0.30% | +0.720% | 1.34 | +2.31 | 365 | +0.347% | 1.17 | +0.91 | NO | **SURVIVED_OOS_POSITIVE_WEAK** |
| 17 | `fb_carry_pos_72h` | `funding_basis` | `ALL` | 1609 | +0.535% | 0.30% | +0.235% | 6.64 | +21.85 | 74 | -0.044% | 0.37 | -2.93 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 18 | `fb_basis_prem_snap_24h` | `funding_basis` | `ALL` | 1276 | +0.451% | 0.30% | +0.151% | 3.84 | +16.80 | 17 | -0.813% | 0.44 | -0.96 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 19 | `fb_carry_pos_168h` | `funding_basis` | `RANGE` | 334 | +1.053% | 0.30% | +0.753% | 27.04 | +15.84 | 7 | +0.228% | 99.00 | +3.67 | YES | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 20 | `fb_carry_pos_72h` | `funding_basis` | `RANGE` | 674 | +0.540% | 0.30% | +0.240% | 6.94 | +14.35 | 10 | -0.047% | 0.11 | -3.06 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 21 | `fb_carry_pos_168h` | `funding_basis` | `UP_TREND` | 245 | +1.059% | 0.30% | +0.759% | 38.44 | +13.67 | 2 | +0.164% | 99.00 | +1.10 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 22 | `fb_carry_pos_72h` | `funding_basis` | `UP_TREND` | 421 | +0.549% | 0.30% | +0.249% | 9.12 | +12.22 | 4 | -0.051% | 0.15 | -1.55 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 23 | `fb_carry_pos_72h` | `funding_basis` | `UP_VOLATILE` | 348 | +0.597% | 0.30% | +0.297% | 9.17 | +12.09 | 55 | -0.036% | 0.45 | -2.31 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 24 | `fb_basis_prem_snap_24h` | `funding_basis` | `UP_TREND` | 301 | +0.483% | 0.30% | +0.183% | 6.63 | +11.79 | 1 | +0.152% | 99.00 | +0.00 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 25 | `fb_basis_prem_snap_24h` | `funding_basis` | `UP_VOLATILE` | 375 | +0.477% | 0.30% | +0.177% | 4.76 | +10.86 | 4 | +0.099% | 2.43 | +0.52 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 26 | `fb_basis_prem_snap_24h` | `funding_basis` | `RANGE` | 469 | +0.457% | 0.30% | +0.157% | 4.24 | +10.60 | 6 | -2.551% | 0.00 | -2.05 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 27 | `fb_carry_pos_168h` | `funding_basis` | `DOWN_TREND` | 53 | +1.035% | 0.30% | +0.735% | 19.59 | +7.12 | 0 | +0.000% | 0.00 | +0.00 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 28 | `fb_basis_disc_snap_24h` | `funding_basis` | `ALL` | 817 | +0.596% | 0.30% | +0.296% | 3.84 | +5.60 | 170 | -0.060% | 0.58 | -2.37 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 29 | `fb_carry_pos_72h` | `funding_basis` | `DOWN_TREND` | 94 | +0.427% | 0.30% | +0.127% | 4.30 | +4.18 | 0 | +0.000% | 0.00 | +0.00 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 30 | `mom_ts_4h_7d_trend_long` | `momentum_4h_1d` | `RANGE` | 1471 | +1.497% | 0.30% | +1.197% | 1.40 | +3.85 | 698 | -0.543% | 0.83 | -1.73 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 31 | `mom_ts_4h_7d_trend_long` | `momentum_4h_1d` | `UP_TREND` | 1184 | +1.366% | 0.30% | +1.066% | 1.39 | +3.59 | 683 | -0.048% | 0.98 | -0.15 | IS_ONLY | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 32 | `fb_basis_disc_snap_24h` | `funding_basis` | `UP_TREND` | 91 | +0.456% | 0.30% | +0.156% | 3.42 | +3.07 | 11 | -0.128% | 0.27 | -1.86 | NO | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 33 | `volexp_4h_flush_snapback` | `volatility_expansion` | `UP_VOLATILE` | 106 | +4.013% | 0.30% | +3.713% | 2.45 | +3.07 | 34 | -0.995% | 0.72 | -0.76 | NO | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 34 | `fb_basis_disc_snap_24h` | `funding_basis` | `RANGE` | 227 | +0.560% | 0.30% | +0.260% | 3.52 | +2.93 | 45 | -0.049% | 0.69 | -0.74 | NO | **SURVIVED_IS_ONLY_OOS_FAIL** |
| 35 | `fb_basis_disc_snap_24h` | `funding_basis` | `DOWN_TREND` | 100 | +0.741% | 0.30% | +0.441% | 5.61 | +2.13 | 20 | -0.111% | 0.28 | -2.24 | NO | **SURVIVED_IS_ONLY_OOS_FAIL** |

### Top Surviving Details & Data Provenance

- **`fb_carry_pos_168h` in `ALL` (`funding_basis` -- SURVIVED_OOS_CONFIRMED)**: IS `2020-02-02..2024-04-15` (n=857, gross=+1.050%, cost=0.30%, net=+0.750%, PF=29.52, t=+25.11); OOS `2024-11-11..2025-10-18` (n=49, net=+0.191%, PF=8.67, t=+5.14). Source: Binance UM Futures fundingRate + perp 1h (data.binance.vision) + spot 1h.
- **`fb_carry_pos_168h` in `UP_VOLATILE` (`funding_basis` -- SURVIVED_OOS_CONFIRMED)**: IS `2020-02-02..2024-04-15` (n=191, gross=+1.110%, cost=0.30%, net=+0.810%, PF=97.94, t=+12.24); OOS `2024-11-11..2025-10-18` (n=35, net=+0.199%, PF=13.79, t=+4.61). Source: Binance UM Futures fundingRate + perp 1h (data.binance.vision) + spot 1h.
- **`mom_ts_1d_donch20_long` in `ALL` (`momentum_4h_1d` -- SURVIVED_OOS_CONFIRMED)**: IS `2020-02-02..2024-06-19` (n=566, gross=+8.089%, cost=0.30%, net=+7.789%, PF=2.34, t=+5.93); OOS `2024-07-10..2026-11-09` (n=356, net=+3.500%, PF=1.62, t=+2.57). Source: Binance spot 5m->1h (data5m/*.npy).
- **`mom_ts_1d_donch20_long` in `UP_VOLATILE` (`momentum_4h_1d` -- SURVIVED_OOS_CONFIRMED)**: IS `2020-02-02..2024-06-19` (n=229, gross=+10.655%, cost=0.30%, net=+10.355%, PF=2.72, t=+4.15); OOS `2024-07-10..2026-11-09` (n=138, net=+7.382%, PF=2.22, t=+2.60). Source: Binance spot 5m->1h (data5m/*.npy).
- **`volexp_4h_flush_snapback` in `ALL` (`volatility_expansion` -- SURVIVED_OOS_CONFIRMED)**: IS `2020-02-12..2024-06-19` (n=286, gross=+2.283%, cost=0.30%, net=+1.983%, PF=1.67, t=+3.05); OOS `2024-07-05..2026-12-16` (n=151, net=+4.899%, PF=4.21, t=+6.58). Source: Binance spot 5m->1h (data5m/*.npy).
- **`mom_ts_4h_7d_trend_long` in `UP_VOLATILE` (`momentum_4h_1d` -- SURVIVED_OOS_CONFIRMED)**: IS `2020-02-02..2024-06-30` (n=854, gross=+1.889%, cost=0.30%, net=+1.589%, PF=1.39, t=+2.97); OOS `2024-07-01..2026-12-17` (n=458, net=+1.899%, PF=1.54, t=+2.87). Source: Binance spot 5m->1h (data5m/*.npy).
- **`mom_xs_7d_top3_long` in `ALL` (`momentum_4h_1d` -- SURVIVED_OOS_CONFIRMED)**: IS `2020-02-05..2024-06-27` (n=229, gross=+3.112%, cost=0.16%, net=+2.955%, PF=1.75, t=+2.75); OOS `2024-07-04..2026-12-17` (n=128, net=+2.574%, PF=1.90, t=+2.31). Source: Binance spot 5m->1h (data5m/*.npy).
- **`mom_ts_4h_7d_trend_long` in `ALL` (`momentum_4h_1d` -- SURVIVED_OOS_POSITIVE_WEAK)**: IS `2020-02-02..2024-06-30` (n=3954, gross=+1.446%, cost=0.30%, net=+1.146%, PF=1.36, t=+5.90); OOS `2024-07-01..2026-12-17` (n=2124, net=+0.259%, PF=1.08, t=+1.20). Source: Binance spot 5m->1h (data5m/*.npy).
- **`fb_squeeze_short_bounce_24h` in `ALL` (`funding_basis` -- SURVIVED_OOS_POSITIVE_WEAK)**: IS `2020-02-17..2024-06-28` (n=1473, gross=+1.160%, cost=0.20%, net=+0.960%, PF=1.52, t=+4.93); OOS `2024-07-03..2026-11-30` (n=543, net=+0.352%, PF=1.22, t=+1.43). Source: Binance UM Futures fundingRate + perp 1h (data.binance.vision) + spot 1h.
- **`fb_squeeze_short_bounce_24h` in `DOWN_VOLATILE` (`funding_basis` -- SURVIVED_OOS_POSITIVE_WEAK)**: IS `2020-02-17..2024-06-28` (n=376, gross=+1.959%, cost=0.20%, net=+1.759%, PF=1.70, t=+3.54); OOS `2024-07-03..2026-11-30` (n=119, net=+0.655%, PF=1.38, t=+1.14). Source: Binance UM Futures fundingRate + perp 1h (data.binance.vision) + spot 1h.
- **`fb_basis_disc_snap_24h` in `DOWN_VOLATILE` (`funding_basis` -- SURVIVED_OOS_POSITIVE_WEAK)**: IS `2020-02-07..2024-06-19` (n=192, gross=+0.693%, cost=0.30%, net=+0.393%, PF=4.01, t=+3.14); OOS `2024-07-05..2026-12-16` (n=35, net=+0.016%, PF=1.16, t=+0.26). Source: Binance UM Futures perp 1h + fundingRate (data.binance.vision) + spot 1h.
- **`mom_ts_1d_donch20_long` in `RANGE` (`momentum_4h_1d` -- SURVIVED_OOS_POSITIVE_WEAK)**: IS `2020-02-02..2024-06-19` (n=47, gross=+17.816%, cost=0.30%, net=+17.516%, PF=5.38, t=+3.08); OOS `2024-07-10..2026-11-09` (n=18, net=+1.018%, PF=1.25, t=+0.36). Source: Binance spot 5m->1h (data5m/*.npy).

## 3. Open Strategy Space Cross-Check (`regime_exclusions.json`)

- **`UP_TREND`**: Excluded=['bounce', 'vol_break'] | Open=['range_mean_reversion', 'momentum_4h_1d', 'funding_basis', 'volatility_expansion', 'deep_pool_memecoin_scalp'] | OOS-Confirmed Hunter Leads=['(none)']
- **`UP_VOLATILE`**: Excluded=['bounce', 'vol_break'] | Open=['range_mean_reversion', 'momentum_4h_1d', 'funding_basis', 'volatility_expansion', 'deep_pool_memecoin_scalp'] | OOS-Confirmed Hunter Leads=['fb_carry_pos_168h', 'mom_ts_1d_donch20_long', 'mom_ts_4h_7d_trend_long']
- **`RANGE`**: Excluded=['bounce', 'range_mean_reversion', 'vol_break'] | Open=['momentum_4h_1d', 'funding_basis', 'volatility_expansion', 'deep_pool_memecoin_scalp'] | OOS-Confirmed Hunter Leads=['(none)']
- **`DOWN_TREND`**: Excluded=['bounce', 'vol_break'] | Open=['range_mean_reversion', 'momentum_4h_1d', 'funding_basis', 'volatility_expansion', 'deep_pool_memecoin_scalp'] | OOS-Confirmed Hunter Leads=['(none)']
- **`DOWN_VOLATILE`**: Excluded=['bounce', 'vol_break'] | Open=['range_mean_reversion', 'momentum_4h_1d', 'funding_basis', 'volatility_expansion', 'deep_pool_memecoin_scalp'] | OOS-Confirmed Hunter Leads=['(none)']
- **`THIN`**: Excluded=['bounce', 'vol_break'] | Open=['range_mean_reversion', 'momentum_4h_1d', 'funding_basis', 'volatility_expansion', 'deep_pool_memecoin_scalp'] | OOS-Confirmed Hunter Leads=['(none)']

## 4. Dead Ends Logged & Dropped

| Trial | Candidate | Family | Regime | IS n | IS Gross | Cost | IS Net | IS t | OOS n | OOS Net | Drop Reason |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| MH-0006 | `fb_carry_pos_72h` | `funding_basis` | `DOWN_VOLATILE` | 55 | +0.232% | 0.30% | -0.068% | -1.24 | 5 | -0.123% | gross<=cost (0.232%<=0.30%); net_ev_is<=0 (-0.068%); t_is<2.0 (-1.24) |
| MH-0007 | `fb_carry_pos_72h` | `funding_basis` | `THIN` | 17 | +0.303% | 0.30% | +0.003% | +0.05 | 0 | +0.000% | is_n<30 (n=17); t_is<2.0 (0.05) |
| MH-0013 | `fb_carry_pos_168h` | `funding_basis` | `DOWN_VOLATILE` | 24 | +0.576% | 0.30% | +0.276% | +1.39 | 5 | +0.098% | is_n<30 (n=24); t_is<2.0 (1.39) |
| MH-0014 | `fb_carry_pos_168h` | `funding_basis` | `THIN` | 10 | +0.777% | 0.30% | +0.477% | +3.47 | 0 | +0.000% | is_n<30 (n=10) |
| MH-0015 | `fb_squeeze_long_fade_24h` | `funding_basis` | `ALL` | 2406 | -0.574% | 0.20% | -0.774% | -3.32 | 20 | -0.595% | gross<=cost (-0.574%<=0.20%); net_ev_is<=0 (-0.774%); t_is<2.0 (-3.32) |
| MH-0016 | `fb_squeeze_long_fade_24h` | `funding_basis` | `UP_TREND` | 695 | -0.330% | 0.20% | -0.530% | -2.11 | 2 | +0.660% | gross<=cost (-0.330%<=0.20%); net_ev_is<=0 (-0.530%); t_is<2.0 (-2.11) |
| MH-0017 | `fb_squeeze_long_fade_24h` | `funding_basis` | `UP_VOLATILE` | 630 | -1.260% | 0.20% | -1.460% | -3.07 | 13 | -1.260% | gross<=cost (-1.260%<=0.20%); net_ev_is<=0 (-1.460%); t_is<2.0 (-3.07) |
| MH-0018 | `fb_squeeze_long_fade_24h` | `funding_basis` | `RANGE` | 939 | -0.065% | 0.20% | -0.265% | -1.16 | 1 | +0.445% | gross<=cost (-0.065%<=0.20%); net_ev_is<=0 (-0.265%); t_is<2.0 (-1.16) |
| MH-0019 | `fb_squeeze_long_fade_24h` | `funding_basis` | `DOWN_TREND` | 83 | +0.876% | 0.20% | +0.676% | +1.08 | 0 | +0.000% | t_is<2.0 (1.08) |
| MH-0020 | `fb_squeeze_long_fade_24h` | `funding_basis` | `DOWN_VOLATILE` | 48 | -7.584% | 0.20% | -7.784% | -0.98 | 4 | +0.678% | gross<=cost (-7.584%<=0.20%); net_ev_is<=0 (-7.784%); t_is<2.0 (-0.98) |
| MH-0021 | `fb_squeeze_long_fade_24h` | `funding_basis` | `THIN` | 11 | -0.453% | 0.20% | -0.653% | -0.66 | 0 | +0.000% | is_n<30 (n=11); gross<=cost (-0.453%<=0.20%); net_ev_is<=0 (-0.653%); t_is<2.0 (-0.66) |
| MH-0023 | `fb_squeeze_short_bounce_24h` | `funding_basis` | `UP_TREND` | 126 | +0.796% | 0.20% | +0.596% | +1.24 | 44 | +0.569% | t_is<2.0 (1.24) |
| MH-0024 | `fb_squeeze_short_bounce_24h` | `funding_basis` | `UP_VOLATILE` | 159 | +2.110% | 0.20% | +1.910% | +1.98 | 56 | +2.051% | t_is<2.0 (1.98) |
| MH-0025 | `fb_squeeze_short_bounce_24h` | `funding_basis` | `RANGE` | 353 | +0.589% | 0.20% | +0.389% | +1.55 | 154 | -0.050% | t_is<2.0 (1.55) |
| MH-0026 | `fb_squeeze_short_bounce_24h` | `funding_basis` | `DOWN_TREND` | 241 | +0.823% | 0.20% | +0.623% | +1.75 | 109 | -0.381% | t_is<2.0 (1.75) |
| MH-0028 | `fb_squeeze_short_bounce_24h` | `funding_basis` | `THIN` | 218 | +0.595% | 0.20% | +0.395% | +1.31 | 61 | +0.369% | t_is<2.0 (1.31) |
| MH-0029 | `fb_settlement_post_1h` | `funding_basis` | `ALL` | 6704 | -0.201% | 0.20% | -0.401% | -17.66 | 79 | -0.011% | gross<=cost (-0.201%<=0.20%); net_ev_is<=0 (-0.401%); t_is<2.0 (-17.66) |
| MH-0030 | `fb_settlement_post_1h` | `funding_basis` | `UP_TREND` | 1910 | -0.192% | 0.20% | -0.392% | -11.09 | 2 | -1.004% | gross<=cost (-0.192%<=0.20%); net_ev_is<=0 (-0.392%); t_is<2.0 (-11.09) |
| MH-0031 | `fb_settlement_post_1h` | `funding_basis` | `UP_VOLATILE` | 1700 | -0.362% | 0.20% | -0.562% | -8.87 | 59 | +0.038% | gross<=cost (-0.362%<=0.20%); net_ev_is<=0 (-0.562%); t_is<2.0 (-8.87) |
| MH-0032 | `fb_settlement_post_1h` | `funding_basis` | `RANGE` | 2697 | -0.129% | 0.20% | -0.329% | -11.59 | 9 | +0.216% | gross<=cost (-0.129%<=0.20%); net_ev_is<=0 (-0.329%); t_is<2.0 (-11.59) |
| MH-0033 | `fb_settlement_post_1h` | `funding_basis` | `DOWN_TREND` | 236 | +0.106% | 0.20% | -0.094% | -1.14 | 0 | +0.000% | gross<=cost (0.106%<=0.20%); net_ev_is<=0 (-0.094%); t_is<2.0 (-1.14) |
| MH-0034 | `fb_settlement_post_1h` | `funding_basis` | `DOWN_VOLATILE` | 116 | -0.339% | 0.20% | -0.539% | -2.39 | 9 | -0.344% | gross<=cost (-0.339%<=0.20%); net_ev_is<=0 (-0.539%); t_is<2.0 (-2.39) |
| MH-0035 | `fb_settlement_post_1h` | `funding_basis` | `THIN` | 45 | -0.069% | 0.20% | -0.269% | -2.45 | 0 | +0.000% | gross<=cost (-0.069%<=0.20%); net_ev_is<=0 (-0.269%); t_is<2.0 (-2.45) |
| MH-0040 | `fb_basis_prem_snap_24h` | `funding_basis` | `DOWN_TREND` | 48 | +0.300% | 0.30% | -0.000% | -0.00 | 0 | +0.000% | gross<=cost (0.300%<=0.30%); net_ev_is<=0 (-0.000%); t_is<2.0 (-0.00) |
| MH-0041 | `fb_basis_prem_snap_24h` | `funding_basis` | `DOWN_VOLATILE` | 62 | +0.287% | 0.30% | -0.013% | -0.29 | 6 | +0.157% | gross<=cost (0.287%<=0.30%); net_ev_is<=0 (-0.013%); t_is<2.0 (-0.29) |
| MH-0042 | `fb_basis_prem_snap_24h` | `funding_basis` | `THIN` | 21 | +0.199% | 0.30% | -0.101% | -2.55 | 0 | +0.000% | is_n<30 (n=21); gross<=cost (0.199%<=0.30%); net_ev_is<=0 (-0.101%); t_is<2.0 (-2.55) |
| MH-0049 | `fb_basis_disc_snap_24h` | `funding_basis` | `THIN` | 91 | +0.207% | 0.30% | -0.093% | -3.84 | 33 | -0.229% | gross<=cost (0.207%<=0.30%); net_ev_is<=0 (-0.093%); t_is<2.0 (-3.84) |
| MH-0054 | `mom_ts_1d_donch20_long` | `momentum_4h_1d` | `DOWN_TREND` | 0 | +0.000% | 0.30% | +0.000% | +0.00 | 0 | +0.000% | is_n<30 (n=0); gross<=cost (0.000%<=0.30%); net_ev_is<=0 (0.000%); t_is<2.0 (0.00) |
| MH-0055 | `mom_ts_1d_donch20_long` | `momentum_4h_1d` | `DOWN_VOLATILE` | 0 | +0.000% | 0.30% | +0.000% | +0.00 | 0 | +0.000% | is_n<30 (n=0); gross<=cost (0.000%<=0.30%); net_ev_is<=0 (0.000%); t_is<2.0 (0.00) |
| MH-0056 | `mom_ts_1d_donch20_long` | `momentum_4h_1d` | `THIN` | 10 | +8.125% | 0.30% | +7.825% | +1.46 | 7 | -4.427% | is_n<30 (n=10); t_is<2.0 (1.46) |
| MH-0061 | `mom_ts_4h_7d_trend_long` | `momentum_4h_1d` | `DOWN_TREND` | 72 | +0.502% | 0.30% | +0.202% | +0.20 | 41 | +1.333% | t_is<2.0 (0.20) |
| MH-0062 | `mom_ts_4h_7d_trend_long` | `momentum_4h_1d` | `DOWN_VOLATILE` | 78 | +2.189% | 0.30% | +1.889% | +0.90 | 41 | -1.435% | t_is<2.0 (0.90) |
| MH-0063 | `mom_ts_4h_7d_trend_long` | `momentum_4h_1d` | `THIN` | 295 | +0.257% | 0.30% | -0.043% | -0.10 | 203 | +0.477% | gross<=cost (0.257%<=0.30%); net_ev_is<=0 (-0.043%); t_is<2.0 (-0.10) |
| MH-0064 | `mom_ts_1d_short_down` | `momentum_4h_1d` | `ALL` | 495 | -1.981% | 0.30% | -2.281% | -3.28 | 401 | -0.703% | gross<=cost (-1.981%<=0.30%); net_ev_is<=0 (-2.281%); t_is<2.0 (-3.28) |
| MH-0065 | `mom_ts_1d_short_down` | `momentum_4h_1d` | `UP_TREND` | 0 | +0.000% | 0.30% | +0.000% | +0.00 | 0 | +0.000% | is_n<30 (n=0); gross<=cost (0.000%<=0.30%); net_ev_is<=0 (0.000%); t_is<2.0 (0.00) |
| MH-0066 | `mom_ts_1d_short_down` | `momentum_4h_1d` | `UP_VOLATILE` | 0 | +0.000% | 0.30% | +0.000% | +0.00 | 5 | +0.187% | is_n<30 (n=0); gross<=cost (0.000%<=0.30%); net_ev_is<=0 (0.000%); t_is<2.0 (0.00) |
| MH-0067 | `mom_ts_1d_short_down` | `momentum_4h_1d` | `RANGE` | 19 | +3.729% | 0.30% | +3.429% | +1.01 | 32 | -3.159% | is_n<30 (n=19); t_is<2.0 (1.01) |
| MH-0068 | `mom_ts_1d_short_down` | `momentum_4h_1d` | `DOWN_TREND` | 213 | -0.574% | 0.30% | -0.874% | -0.90 | 174 | -0.054% | gross<=cost (-0.574%<=0.30%); net_ev_is<=0 (-0.874%); t_is<2.0 (-0.90) |
| MH-0069 | `mom_ts_1d_short_down` | `momentum_4h_1d` | `DOWN_VOLATILE` | 211 | -4.306% | 0.30% | -4.606% | -4.17 | 162 | -0.302% | gross<=cost (-4.306%<=0.30%); net_ev_is<=0 (-4.606%); t_is<2.0 (-4.17) |
| MH-0070 | `mom_ts_1d_short_down` | `momentum_4h_1d` | `THIN` | 52 | -0.392% | 0.30% | -0.692% | -0.29 | 28 | -4.403% | gross<=cost (-0.392%<=0.30%); net_ev_is<=0 (-0.692%); t_is<2.0 (-0.29) |
| MH-0072 | `mom_xs_7d_top3_long` | `momentum_4h_1d` | `UP_TREND` | 45 | +4.376% | 0.17% | +4.209% | +1.65 | 31 | +4.565% | t_is<2.0 (1.65) |
| MH-0073 | `mom_xs_7d_top3_long` | `momentum_4h_1d` | `UP_VOLATILE` | 30 | +4.739% | 0.14% | +4.596% | +1.71 | 9 | +2.645% | t_is<2.0 (1.71) |
| MH-0074 | `mom_xs_7d_top3_long` | `momentum_4h_1d` | `RANGE` | 86 | +2.623% | 0.16% | +2.464% | +1.19 | 50 | +3.504% | t_is<2.0 (1.19) |
| MH-0075 | `mom_xs_7d_top3_long` | `momentum_4h_1d` | `DOWN_TREND` | 30 | +3.324% | 0.14% | +3.184% | +1.75 | 15 | +2.895% | t_is<2.0 (1.75) |
| MH-0076 | `mom_xs_7d_top3_long` | `momentum_4h_1d` | `DOWN_VOLATILE` | 29 | +3.555% | 0.17% | +3.386% | +1.59 | 22 | -2.732% | is_n<30 (n=29); t_is<2.0 (1.59) |
| MH-0077 | `mom_xs_7d_top3_long` | `momentum_4h_1d` | `THIN` | 9 | -6.083% | 0.17% | -6.249% | -1.15 | 1 | +5.634% | is_n<30 (n=9); gross<=cost (-6.083%<=0.17%); net_ev_is<=0 (-6.249%); t_is<2.0 (-1.15) |
| MH-0078 | `mom_xs_7d_ls_top3_bot3` | `momentum_4h_1d` | `ALL` | 229 | +1.023% | 0.17% | +0.852% | +1.84 | 128 | +1.025% | t_is<2.0 (1.84) |
| MH-0079 | `mom_xs_7d_ls_top3_bot3` | `momentum_4h_1d` | `UP_TREND` | 45 | +2.684% | 0.18% | +2.507% | +1.95 | 31 | +2.079% | t_is<2.0 (1.95) |
| MH-0080 | `mom_xs_7d_ls_top3_bot3` | `momentum_4h_1d` | `UP_VOLATILE` | 30 | -0.865% | 0.16% | -1.023% | -0.78 | 9 | -0.408% | gross<=cost (-0.865%<=0.16%); net_ev_is<=0 (-1.023%); t_is<2.0 (-0.78) |
| MH-0081 | `mom_xs_7d_ls_top3_bot3` | `momentum_4h_1d` | `RANGE` | 86 | +1.391% | 0.17% | +1.221% | +1.47 | 50 | +1.448% | t_is<2.0 (1.47) |
| MH-0082 | `mom_xs_7d_ls_top3_bot3` | `momentum_4h_1d` | `DOWN_TREND` | 30 | +1.006% | 0.15% | +0.854% | +1.09 | 15 | +1.214% | t_is<2.0 (1.09) |
| MH-0083 | `mom_xs_7d_ls_top3_bot3` | `momentum_4h_1d` | `DOWN_VOLATILE` | 29 | -0.523% | 0.19% | -0.714% | -0.97 | 22 | -1.124% | is_n<30 (n=29); gross<=cost (-0.523%<=0.19%); net_ev_is<=0 (-0.714%); t_is<2.0 (-0.97) |
| MH-0084 | `mom_xs_7d_ls_top3_bot3` | `momentum_4h_1d` | `THIN` | 9 | +0.536% | 0.20% | +0.336% | +0.24 | 1 | +4.515% | is_n<30 (n=9); t_is<2.0 (0.24) |
| MH-0087 | `volexp_4h_squeeze_break` | `volatility_expansion` | `UP_VOLATILE` | 27 | +1.418% | 0.30% | +1.118% | +0.49 | 15 | -5.392% | is_n<30 (n=27); t_is<2.0 (0.49) |
| MH-0088 | `volexp_4h_squeeze_break` | `volatility_expansion` | `RANGE` | 225 | +0.891% | 0.30% | +0.591% | +1.07 | 107 | +1.042% | t_is<2.0 (1.07) |
| MH-0089 | `volexp_4h_squeeze_break` | `volatility_expansion` | `DOWN_TREND` | 66 | +0.582% | 0.30% | +0.282% | +0.38 | 31 | +1.484% | t_is<2.0 (0.38) |
| MH-0090 | `volexp_4h_squeeze_break` | `volatility_expansion` | `DOWN_VOLATILE` | 2 | +14.685% | 0.30% | +14.385% | +1.39 | 17 | -6.962% | is_n<30 (n=2); t_is<2.0 (1.39) |
| MH-0091 | `volexp_4h_squeeze_break` | `volatility_expansion` | `THIN` | 130 | +0.217% | 0.30% | -0.083% | -0.20 | 126 | +0.800% | gross<=cost (0.217%<=0.30%); net_ev_is<=0 (-0.083%); t_is<2.0 (-0.20) |
| MH-0093 | `volexp_4h_flush_snapback` | `volatility_expansion` | `UP_TREND` | 8 | +3.322% | 0.30% | +3.022% | +2.10 | 1 | -15.864% | is_n<30 (n=8) |
| MH-0095 | `volexp_4h_flush_snapback` | `volatility_expansion` | `RANGE` | 31 | +2.413% | 0.30% | +2.113% | +1.22 | 7 | +2.003% | t_is<2.0 (1.22) |
| MH-0096 | `volexp_4h_flush_snapback` | `volatility_expansion` | `DOWN_TREND` | 22 | -2.921% | 0.30% | -3.221% | -1.38 | 18 | +3.938% | is_n<30 (n=22); gross<=cost (-2.921%<=0.30%); net_ev_is<=0 (-3.221%); t_is<2.0 (-1.38) |
| MH-0097 | `volexp_4h_flush_snapback` | `volatility_expansion` | `DOWN_VOLATILE` | 115 | +1.504% | 0.30% | +1.204% | +1.28 | 89 | +7.905% | t_is<2.0 (1.28) |
| MH-0098 | `volexp_4h_flush_snapback` | `volatility_expansion` | `THIN` | 4 | +4.371% | 0.30% | +4.071% | +1.35 | 2 | +0.504% | is_n<30 (n=4); t_is<2.0 (1.35) |
