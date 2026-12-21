"""Point-in-time universe and survivorship-gate tests.

These tests exist because the first self-backtest failed survivorship with an
ASSERTED reason ("the archive only lists live pairs") that turned out to be
false. The tests below pin the corrected behaviour:

  * a delisted pair is in the snapshot while it was listed and absent after,
  * the gate PASSES on a snapshot that genuinely carries delisted pairs,
  * the gate still FAILS when the declared delisted set is not in the evidence,
  * the gate still FAILS when the universe is all-live,
  * restricting a snapshot cannot be used to drop the delisted pairs.
"""
from __future__ import annotations

import pytest

from evo.universe import (
    UniverseError,
    build_intervals,
    coverage_report,
    month_end_ts,
    month_start_ts,
    parse_month,
    restrict_snapshot,
    snapshot_asof,
    survivorship_meta,
)
from bt.verdict import survivorship_gate

ASOF = "2026-10"

# A tiny hand-built table: two live pairs, two that delisted at different times.
TABLE = {
    "BTCUSDT": {"first": "2017-08", "last": "2026-10", "n": 111},
    "ETHUSDT": {"first": "2017-08", "last": "2026-10", "n": 111},
    "WAVESUSDT": {"first": "2019-01", "last": "2024-06", "n": 66},
    "OMGUSDT": {"first": "2019-04", "last": "2024-06", "n": 63},
    "ANTUSDT": {"first": "2020-08", "last": "2024-02", "n": 43},
}


def _intervals():
    return build_intervals(TABLE, ASOF)


def _bars_for(snapshot, ts):
    """Evidence bars: one row per member, carrying the token name."""
    return [{"token": s, "ts": ts, "c": 1.0} for s in snapshot.members]


# --------------------------------------------------------------- month maths
def test_parse_month_is_strict():
    assert parse_month("2023-06") == (2023, 6)
    for bad in ("2023-6", "2023-13", "202306", "2023-06-01", "", None, 202306):
        with pytest.raises(UniverseError):
            parse_month(bad)


def test_month_bounds_are_inclusive_and_contiguous():
    start = month_start_ts("2024-02")
    end = month_end_ts("2024-02")
    # 2024 is a leap year: February has 29 days.
    assert end - start + 1 == 29 * 86400
    assert month_start_ts("2024-03") == end + 1


def test_month_roundtrip_across_year_boundary():
    assert month_start_ts("2023-12") < month_start_ts("2024-01")
    assert month_end_ts("2023-12") + 1 == month_start_ts("2024-01")


# ------------------------------------------------------------ interval build
def test_live_and_delisted_classification():
    iv = _intervals()
    assert iv["BTCUSDT"].live is True
    assert iv["WAVESUSDT"].live is False
    assert iv["ANTUSDT"].live is False


def test_build_intervals_rejects_malformed_rows():
    with pytest.raises(UniverseError):
        build_intervals({"X": {"first": "2023-01", "last": "2023-05"}}, ASOF)
    with pytest.raises(UniverseError):
        build_intervals({"X": {"first": "2023-05", "last": "2023-01", "n": 5}}, ASOF)
    with pytest.raises(UniverseError):
        build_intervals({"X": {"first": "2023-01", "last": "2023-05", "n": 0}}, ASOF)
    with pytest.raises(UniverseError):
        build_intervals({}, ASOF)


# ------------------------------------------------------- point-in-time property
def test_delisted_pair_present_while_listed_absent_after():
    iv = _intervals()
    # 2023-06: WAVESUSDT and OMGUSDT were still trading.
    mid = snapshot_asof(iv, month_start_ts("2023-06"), "test")
    assert "WAVESUSDT" in mid.members
    assert "OMGUSDT" in mid.members
    assert "WAVESUSDT" in mid.delisted_members

    # 2025-01: both have delisted and must be gone from the snapshot.
    later = snapshot_asof(iv, month_start_ts("2025-01"), "test")
    assert "WAVESUSDT" not in later.members
    assert "OMGUSDT" not in later.members
    # ANTUSDT delisted 2024-02, so it is gone too.
    assert "ANTUSDT" not in later.members
    # The majors are still there.
    assert "BTCUSDT" in later.members


def test_snapshot_includes_delisted_by_construction():
    iv = _intervals()
    snap = snapshot_asof(iv, month_start_ts("2023-06"), "test")
    assert set(snap.delisted_members) == {"WAVESUSDT", "OMGUSDT", "ANTUSDT"}
    assert set(snap.live_members) == {"BTCUSDT", "ETHUSDT"}
    assert len(snap.members) == 5


def test_snapshot_before_any_listing_raises():
    iv = _intervals()
    with pytest.raises(UniverseError):
        snapshot_asof(iv, month_start_ts("2010-01"), "test")


# ------------------------------------------------------------- the gate itself
def test_gate_passes_on_a_genuine_point_in_time_universe():
    iv = _intervals()
    ts = month_start_ts("2023-06")
    snap = snapshot_asof(iv, ts, "binance_vision_monthly_klines_1h")
    meta = survivorship_meta(snap, inception_rule="first_monthly_archive_file")
    result = survivorship_gate(meta, _bars_for(snap, ts))
    assert result["status"] == "PASS", result
    assert result["inactive_declared"] == 3


def test_gate_fails_when_declared_delisted_pairs_are_absent_from_evidence():
    """The exact failure mode the first run hit: a claim with no data behind it."""
    iv = _intervals()
    ts = month_start_ts("2023-06")
    snap = snapshot_asof(iv, ts, "test")
    meta = survivorship_meta(snap, inception_rule="first_monthly_archive_file")
    # Evidence contains only the live pairs.
    bars = [{"token": "BTCUSDT", "ts": ts, "c": 1.0}]
    result = survivorship_gate(meta, bars)
    assert result["status"] == "FAIL"
    assert "absent from sample" in result["reason"]


def test_gate_fails_on_an_all_live_universe():
    """A snapshot with no delisted pairs cannot prove survivorship-free coverage."""
    iv = _intervals()
    ts = month_start_ts("2026-10")
    snap = snapshot_asof(iv, ts, "test")
    assert snap.delisted_members == ()
    with pytest.raises(UniverseError):
        survivorship_meta(snap, inception_rule="first_monthly_archive_file")


def test_gate_fails_when_inactive_flag_is_false():
    iv = _intervals()
    ts = month_start_ts("2023-06")
    snap = snapshot_asof(iv, ts, "test")
    meta = survivorship_meta(snap, inception_rule="first_monthly_archive_file")
    meta["included_inactive_tokens"] = False
    assert survivorship_gate(meta, _bars_for(snap, ts))["status"] == "FAIL"


def test_gate_fails_when_missing_policy_is_not_reject():
    iv = _intervals()
    ts = month_start_ts("2023-06")
    snap = snapshot_asof(iv, ts, "test")
    meta = survivorship_meta(snap, inception_rule="first_monthly_archive_file")
    meta["missing_token_policy"] = "drop"
    assert survivorship_gate(meta, _bars_for(snap, ts))["status"] == "FAIL"


# ------------------------------------------------------------- restriction
def test_restrict_snapshot_keeps_delisted_pairs():
    iv = _intervals()
    ts = month_start_ts("2023-06")
    snap = snapshot_asof(iv, ts, "test")
    narrowed = restrict_snapshot(snap, {"BTCUSDT", "WAVESUSDT"})
    assert set(narrowed.members) == {"BTCUSDT", "WAVESUSDT"}
    assert set(narrowed.delisted_members) == {"WAVESUSDT"}
    meta = survivorship_meta(narrowed, inception_rule="first_monthly_archive_file")
    assert survivorship_gate(meta, _bars_for(narrowed, ts))["status"] == "PASS"


def test_restrict_snapshot_cannot_hide_the_delisted_set():
    """Restricting to live-only leaves no delisted pair, so the gate refuses."""
    iv = _intervals()
    ts = month_start_ts("2023-06")
    snap = snapshot_asof(iv, ts, "test")
    narrowed = restrict_snapshot(snap, {"BTCUSDT", "ETHUSDT"})
    assert narrowed.delisted_members == ()
    with pytest.raises(UniverseError):
        survivorship_meta(narrowed, inception_rule="first_monthly_archive_file")


def test_restrict_snapshot_rejects_empty_coverage():
    iv = _intervals()
    snap = snapshot_asof(iv, month_start_ts("2023-06"), "test")
    with pytest.raises(UniverseError):
        restrict_snapshot(snap, set())


# ------------------------------------------------------------- coverage report
def test_coverage_report_flags_missing_members():
    iv = _intervals()
    ts = month_start_ts("2023-06")
    snap = snapshot_asof(iv, ts, "test")
    bars = {"BTCUSDT": [{"ts": ts}], "WAVESUSDT": [{"ts": ts}]}
    rep = coverage_report(snap, bars)
    assert rep["complete"] is False
    assert "ETHUSDT" in rep["missing"]
    assert rep["delisted_present"] == 1
    assert rep["delisted_missing"] == ["ANTUSDT", "OMGUSDT"]
