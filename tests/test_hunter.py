"""Unit & integration tests for Symbiote v5 Market Hunter."""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np

from hunter.regime_6label import LABELS, label_6_causal, resample_ohlcv
from hunter.scanner import (
    IS_OOS_CUT,
    CandidateSpec,
    MarketHunter,
    TradeEvent,
    summarize_returns,
)
from regime_exclusions import RegimeExclusionLedger


def _make_trades(
    n: int,
    *,
    gross: float,
    cost: float,
    regime: str = "UP_VOLATILE",
    start_ts: int = 1600000000,
    step: int = 86400,
    jitter: float = 0.002,
) -> list[TradeEvent]:
    trades: list[TradeEvent] = []
    for i in range(n):
        t0 = start_ts + i * step
        t1 = t0 + step // 2
        g = gross + (jitter if i % 2 == 0 else -jitter)
        trades.append(TradeEvent("BTC", t0, t1, regime, g, cost, 0.0))
    return trades


def test_cost_filtering_and_dead_end_logging(tmp_path: Path) -> None:
    """Candidates where net_ev <= 0 or gross <= cost must be dropped as DEAD_END."""
    excl_path = tmp_path / "exclusions.json"
    ledger = RegimeExclusionLedger(excl_path)
    ledger.save()

    hunter = MarketHunter(exclusions_path=excl_path, min_is_trades=30, min_is_tstat=2.0)

    # 1. Strong survivor both IS and OOS
    spec_win = CandidateSpec("cand_win", "Winner", "funding_basis", "test_feed", 0.0030, "test")
    tr_win = _make_trades(50, gross=0.015, cost=0.0030, regime="UP_VOLATILE", start_ts=1600000000) + _make_trades(
        40, gross=0.012, cost=0.0030, regime="UP_VOLATILE", start_ts=IS_OOS_CUT + 86400
    )

    # 2. Gross positive (+0.20%) but <= cost (0.30%) -> net -0.10% -> DEAD_END
    spec_cost_kill = CandidateSpec("cand_cost_kill", "CostKilled", "momentum_4h_1d", "test_feed", 0.0030, "test")
    tr_cost_kill = _make_trades(50, gross=0.0020, cost=0.0030, regime="RANGE", start_ts=1600000000)

    # 3. Too few IS trades -> DEAD_END
    spec_small = CandidateSpec("cand_small", "SmallN", "volatility_expansion", "test_feed", 0.0030, "test")
    tr_small = _make_trades(10, gross=0.020, cost=0.0030, regime="DOWN_VOLATILE", start_ts=1600000000)

    results = hunter.evaluate_candidates([
        (spec_win, tr_win),
        (spec_cost_kill, tr_cost_kill),
        (spec_small, tr_small),
    ])

    by_key = {(r.candidate_id, r.regime): r for r in results}

    # Winner survives and is OOS-confirmed
    r_win = by_key[("cand_win", "UP_VOLATILE")]
    assert r_win.verdict == "SURVIVED_OOS_CONFIRMED"
    assert r_win.net_ev_is > 0.01
    assert r_win.net_ev_oos > 0.005
    assert r_win.drop_reason == ""

    # Cost-killed is dropped with explicit gross<=cost and net_ev_is<=0 reasons
    r_ck = by_key[("cand_cost_kill", "RANGE")]
    assert r_ck.verdict == "DEAD_END"
    assert "gross<=cost" in r_ck.drop_reason
    assert "net_ev_is<=0" in r_ck.drop_reason

    # Small sample is dropped
    r_sm = by_key[("cand_small", "DOWN_VOLATILE")]
    assert r_sm.verdict == "DEAD_END"
    assert "is_n<30" in r_sm.drop_reason

    # Report includes both surviving shortlist and dead ends table
    rep_path = hunter.write_mispricings_report(results, tmp_path / "mispricings.md")
    text = rep_path.read_text(encoding="utf-8")
    assert "cand_win" in text
    assert "Dead Ends Logged & Dropped" in text
    assert "cand_cost_kill" in text
    assert "gross<=cost" in text


def test_straddling_trade_excluded_from_is_and_oos(tmp_path: Path) -> None:
    """A trade entered before IS_OOS_CUT and exited after IS_OOS_CUT must not leak into either split."""
    excl_path = tmp_path / "exclusions.json"
    RegimeExclusionLedger(excl_path).save()
    hunter = MarketHunter(exclusions_path=excl_path, min_is_trades=1, min_is_tstat=0.0)

    spec = CandidateSpec("cand_straddle", "Straddle", "funding_basis", "test_feed", 0.001, "test")
    straddle = TradeEvent("BTC", IS_OOS_CUT - 3600, IS_OOS_CUT + 3600, "RANGE", 0.50, 0.001, 0.0)
    results = hunter.evaluate_candidates([(spec, [straddle])])
    r_all = next(r for r in results if r.regime == "ALL")
    assert r_all.n_is == 0
    assert r_all.n_oos == 0


def test_trials_csv_write_and_append(tmp_path: Path) -> None:
    """trials.csv writes a clean header and appends subsequent runs without duplicating headers."""
    excl_path = tmp_path / "exclusions.json"
    RegimeExclusionLedger(excl_path).save()
    hunter = MarketHunter(exclusions_path=excl_path, min_is_trades=30, min_is_tstat=2.0)

    spec = CandidateSpec("cand_a", "CandA", "funding_basis", "test_feed", 0.0030, "test")
    res1 = hunter.evaluate_candidates([(spec, _make_trades(40, gross=0.01, cost=0.0030))])

    csv_path = tmp_path / "trials.csv"
    hunter.write_trials_csv(res1, csv_path, append=False)
    with csv_path.open("r", encoding="utf-8") as fh:
        rows1 = list(csv.DictReader(fh))
    assert len(rows1) == 1 + len(LABELS)  # ALL + 6 regimes

    # Append a second batch
    hunter.write_trials_csv(res1, csv_path, append=True)
    raw_lines = csv_path.read_text(encoding="utf-8").splitlines()
    assert raw_lines[0].startswith("timestamp_utc,trial_id,")
    assert sum(1 for ln in raw_lines if ln.startswith("timestamp_utc,")) == 1
    with csv_path.open("r", encoding="utf-8") as fh:
        rows2 = list(csv.DictReader(fh))
    assert len(rows2) == 2 * (1 + len(LABELS))


def test_regime_exclusion_ledger_integration(tmp_path: Path) -> None:
    """Families marked DO_NOT_RUN in RegimeExclusionLedger must be flagged and dropped in that regime."""
    excl_path = tmp_path / "exclusions.json"
    ledger = RegimeExclusionLedger(excl_path)
    ledger.record_failure(
        "RANGE",
        "range_mean_reversion",
        reason="Failed OOS on 2020-2026 majors",
        failed_gates=("G3_oos_profit_factor",),
        oos_metrics={"oos_pf": 0.71},
    )
    ledger.save()

    hunter = MarketHunter(exclusions_path=excl_path, min_is_trades=30, min_is_tstat=2.0)
    # Even if synthetic IS returns look great, excluded (family, regime) must be blocked
    spec_excl = CandidateSpec("mr_blocked", "BlockedMR", "range_mean_reversion", "test_feed", 0.0030, "test")
    tr_excl = _make_trades(50, gross=0.02, cost=0.0030, regime="RANGE")
    results = hunter.evaluate_candidates([(spec_excl, tr_excl)])
    r_range = next(r for r in results if r.regime == "RANGE")
    assert r_range.ledger_status == "EXCLUDED_IN_LEDGER"
    assert r_range.verdict == "DEAD_END"
    assert "excluded_in_regime_ledger" in r_range.drop_reason

    # Open-space family in RANGE is NOT blocked
    spec_open = CandidateSpec("fb_open", "OpenFB", "funding_basis", "test_feed", 0.0030, "test")
    tr_open = _make_trades(50, gross=0.02, cost=0.0030, regime="RANGE")
    results_open = hunter.evaluate_candidates([(spec_open, tr_open)])
    r_open = next(r for r in results_open if r.regime == "RANGE")
    assert r_open.ledger_status == "OPEN_SPACE"
    assert r_open.verdict != "DEAD_END"


def test_pure_numpy_regime_6label_basic() -> None:
    """Pure-NumPy resample_ohlcv and label_6_causal produce valid 6-label IDs with no NaN crash."""
    n_1h = 24 * 45  # 45 days > 30d min warmup
    ts_1h = 1600000000 + np.arange(n_1h, dtype=np.int64) * 3600
    # Smooth upward trend with small oscillation
    close = 100.0 * np.exp(np.linspace(0.0, 0.4, n_1h) + 0.01 * np.sin(np.arange(n_1h) / 5.0))
    h1 = {
        "ts": ts_1h,
        "o": close * 0.999,
        "h": close * 1.005,
        "l": close * 0.995,
        "c": close,
        "v": np.full(n_1h, 1000.0),
        "qv": np.full(n_1h, 100000.0),
    }
    h4 = resample_ohlcv(h1, 14400)
    lbls = label_6_causal(h1, h4)
    assert len(lbls) == n_1h
    # Early warmup bars are -1, later bars are valid 0..5
    assert int(lbls[0]) == -1
    assert np.all((lbls[-100:] >= 0) & (lbls[-100:] < len(LABELS)))


def test_summarize_returns_empty_and_nonzero() -> None:
    empty = summarize_returns([])
    assert empty["n"] == 0 and empty["pf"] == 0.0 and empty["t_stat"] == 0.0
    stats = summarize_returns(_make_trades(40, gross=0.01, cost=0.002))
    assert stats["n"] == 40
    assert abs(stats["net_ev"] - 0.008) < 1e-9
    assert stats["t_stat"] > 10.0
