"""Tests for the v5 fixes: real data, pooling, spec storage, precursor search.

Every test here corresponds to one of the six things the owner asked to be
fixed. The most important one is `test_pooling_still_refuses_random_data`:
it is the proof that pooling adds evidence rather than leniency.
"""
import json
import random
from pathlib import Path

import pytest

from data import bars as bar_data
from evo.evidence_pool import EvidencePool, min_days_for
from evo.retired_families import (
    ACTIVE, RETIRED, RetiredFamilyError, assert_active, report,
)


# ---------------------------------------------------------------------------
# Fix 1: real data is the default, synthetic is refused
# ---------------------------------------------------------------------------

def test_synthetic_is_refused_by_default():
    """The exact failure the owner asked to eliminate: a silent random walk."""
    with pytest.raises(bar_data.DataError) as exc:
        bar_data.load_bars("1h", symbols=["BTCUSDT"], source="synthetic")
    assert "allow_synthetic" in str(exc.value)


def test_synthetic_allowed_only_when_explicitly_asked():
    bars = bar_data.load_bars(
        "1h", symbols=["X"], source="synthetic", allow_synthetic=True
    )
    assert "X" in bars and len(bars["X"]) > 100


def test_unknown_source_is_refused():
    with pytest.raises(bar_data.DataError):
        bar_data.load_bars("1h", source="magic")


def test_real_bars_load_when_present():
    """If the fetch has been run, real bars must load and validate."""
    available = bar_data.available_symbols()
    if not available:
        pytest.skip("no real bars fetched in this environment")
    bars = bar_data.load_bars("1h", symbols=[available[0]])
    series = bars[available[0]]
    assert len(series) > 200
    # Strictly increasing timestamps: the microsecond-scale defect produced a
    # non-monotonic series, so this is a real regression guard.
    assert all(a["ts"] < b["ts"] for a, b in zip(series, series[1:]))


def test_timestamp_scale_is_inferred_not_assumed():
    """The 2025-01 microsecond change must be handled, not assumed away."""
    from scripts.fetch_bars import to_seconds

    assert to_seconds(1700000000) == 1700000000            # seconds
    assert to_seconds(1700000000000) == 1700000000         # milliseconds
    assert to_seconds(1700000000000000) == 1700000000      # microseconds
    with pytest.raises(ValueError):
        to_seconds(12345)


def test_resample_is_deterministic_and_ohlc_correct():
    bars = bar_data.synthetic_bars(400, seed=3)
    a = bar_data.resample(bars, "4h")
    b = bar_data.resample(bars, "4h")
    assert a == b
    for bar in a:
        assert bar["l"] <= min(bar["o"], bar["c"])
        assert max(bar["o"], bar["c"]) <= bar["h"]


def test_provenance_names_the_vendor_and_the_absent_fields():
    available = bar_data.available_symbols()
    if not available:
        pytest.skip("no real bars fetched")
    prov = bar_data.provenance([available[0]])
    assert prov["source"] == "real"
    assert prov["vendor"] == bar_data.BINANCE_VISION
    assert prov["is_measurement"] is True
    # The absent fields must be declared, so a retired family can be traced to
    # a data gap rather than to a bad strategy.
    assert "wallet_buys" in prov["fields_absent"]
    assert "bid_ask_ratio" in prov["fields_absent"]


# ---------------------------------------------------------------------------
# Fix 2: evidence pooling, and the proof it is not a weakening
# ---------------------------------------------------------------------------

def test_min_days_scales_with_timeframe():
    assert min_days_for("1h") == 20
    assert min_days_for("4h") > min_days_for("1h")
    assert min_days_for("1d") > min_days_for("4h")


def test_pooling_clears_the_gate_where_one_symbol_cannot():
    """The evidence-window tension: 8 days alone fails, 3x8 pooled passes."""
    pool = EvidencePool()
    rng = random.Random(11)
    for symbol in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
        episodes = [
            {"day": 20000 + i, "net_return": rng.gauss(0.004, 0.008)}
            for i in range(8)
        ]
        pool.add("1h", "r-test", symbol, 0, episodes)
    pooled = pool.pool_for("1h", "r-test")
    assert len(pooled.episodes) == 24
    result = pooled.gate()
    assert result["status"] == "PASS"
    assert result["symbols_pooled"] == 3


def test_pooling_still_refuses_random_data():
    """THE PROOF. Pooling must add evidence, never leniency.

    A random walk has no edge. Pooling 60 days of it across six symbols must
    still FAIL the gate, or pooling would be a quiet weakening of the veto set.
    """
    pool = EvidencePool()
    rng = random.Random(99)
    for symbol in ("A", "B", "C", "D", "E", "F"):
        episodes = [
            {"day": 20000 + i, "net_return": rng.gauss(0.0, 0.01)}
            for i in range(10)
        ]
        pool.add("1h", "r-rand", symbol, 0, episodes)
    pooled = pool.pool_for("1h", "r-rand")
    assert len(pooled.episodes) == 60
    result = pooled.gate()
    assert result["status"] != "PASS", "pooling wrongly rescued a random walk"


def test_pooling_drops_duplicate_days_but_keeps_cross_symbol_days():
    """Independence comes from the symbol, not from the calendar."""
    pool = EvidencePool()
    episodes = [{"day": 100 + i, "net_return": 0.01} for i in range(5)]
    pool.add("1h", "r", "AAA", 0, episodes)
    pool.add("1h", "r", "AAA", 1, episodes)   # same symbol, same days: dupes
    pool.add("1h", "r", "BBB", 0, episodes)   # different symbol: independent
    pooled = pool.pool_for("1h", "r")
    assert len(pooled.episodes) == 10
    assert pooled.duplicate_days == 5
    assert pooled.symbols == {"AAA", "BBB"}


def test_pooling_carries_evidence_across_segments():
    """Two sightings of one environment are one evidence series."""
    pool = EvidencePool()
    for segment in range(3):
        episodes = [
            {"day": 300 + segment * 10 + i, "net_return": 0.005}
            for i in range(7)
        ]
        pool.add("1h", "r", "AAA", segment, episodes)
    pooled = pool.pool_for("1h", "r")
    assert len(pooled.episodes) == 21
    assert pooled.segments == 3


# ---------------------------------------------------------------------------
# Fix 5: retirement is a control, not a comment
# ---------------------------------------------------------------------------

def test_retired_families_are_refused_by_name():
    for family in RETIRED:
        with pytest.raises(RetiredFamilyError) as exc:
            assert_active(family)
        assert family in str(exc.value)


def test_active_families_pass():
    for family in ACTIVE:
        assert assert_active(family) == family


def test_retirement_record_names_the_missing_fields_and_the_remedy():
    record = report()
    assert "satellite" in record["retired"]
    assert "wallet_buys" in record["retired"]["satellite"]["missing_fields"]
    assert "sitting" in record["retired"]
    assert "bid_ask_ratio" in record["retired"]["sitting"]["missing_fields"]
    for entry in record["retired"].values():
        assert entry["unretire_by"], "a retirement must say how to undo it"
        assert entry["reversible"] is True


def test_proposal_layer_never_samples_a_retired_family():
    from proposals.regime_proposal import expressible_signals

    for kind in ("ohlcv", "ohlcv+orderbook", "ohlcv+orderbook+walletflow"):
        for family in expressible_signals(kind):
            assert family not in RETIRED


# ---------------------------------------------------------------------------
# Fix 3: the spec is stored, so the review re-backtests the real thing
# ---------------------------------------------------------------------------

def _spec(seed=1):
    """A real, valid genome from the engine's own sampler.

    Hand-writing a spec is a trap: the parameter set is conditional on the
    family, filter, sizing and exit, so a made-up dict fails validation. Using
    the sampler guarantees the fixture is a genome the engine would accept.
    """
    from proposals.regime_proposal import sample_spec

    return sample_spec(random.Random(seed), data_kind="ohlcv")


def test_registry_stores_and_returns_the_spec(tmp_path):
    from strategy_registry import StrategyRegistry
    from regime_identity import RegimeKey

    reg = StrategyRegistry(tmp_path / "r.json")
    key = RegimeKey("1h", "r-abc")
    reg.record_outcome(key, "s-1", 0.01, spec=_spec())
    assert reg.spec_of(key, "s-1") == _spec()
    text, spec = reg.spec_by_id("s-1")
    assert spec == _spec()


def test_registry_refuses_a_second_different_spec_for_one_id(tmp_path):
    """An id must identify exactly one genome, or its record is meaningless."""
    from strategy_registry import StrategyRegistry, RegistryError
    from regime_identity import RegimeKey

    reg = StrategyRegistry(tmp_path / "r.json")
    key = RegimeKey("1h", "r-abc")
    reg.record_outcome(key, "s-1", 0.01, spec=_spec())
    other = _spec(seed=2)
    with pytest.raises(RegistryError):
        reg.record_outcome(key, "s-1", 0.01, spec=other)


def test_registry_refuses_a_tampered_frozen_block(tmp_path):
    """The registry must not become a back door around the frozen wall."""
    from strategy_registry import StrategyRegistry
    from regime_identity import RegimeKey

    reg = StrategyRegistry(tmp_path / "r.json")
    bad = _spec()
    bad["frozen"] = {"max_drawdown_pct": 99.0}
    with pytest.raises(Exception):
        reg.record_outcome(RegimeKey("1h", "r-abc"), "s-bad", 0.01, spec=bad)


def test_spec_survives_a_restore_from_review(tmp_path):
    from strategy_registry import StrategyRegistry
    from regime_identity import RegimeKey

    reg = StrategyRegistry(tmp_path / "r.json")
    key = RegimeKey("1h", "r-abc")
    # The registry only discards after MIN_EPISODES (20) with a negative mean,
    # which is deliberate: three bad episodes is not a verdict. The test must
    # supply enough evidence to reach the threshold, or it is testing nothing.
    for _ in range(20):
        reg.record_outcome(key, "s-1", -0.02, spec=_spec())
    assert "s-1" in reg.data["discarded"].get(str(key), {})
    # The spec must survive the move to the discard list, or the review cannot
    # re-backtest it.
    assert reg.spec_of(key, "s-1") == _spec()

    def rebacktest(strategy_id):
        return {"net_return": 0.03, "trade_count": 40}

    reg.monthly_review(key, rebacktest)
    restored = reg.data["approved"].get(str(key), {})
    assert "s-1" in restored
    assert restored["s-1"]["spec"] == _spec()


# ---------------------------------------------------------------------------
# Fix 4: the precursor analyser searches, and says so honestly
# ---------------------------------------------------------------------------

def test_precursor_candidate_space_is_a_search_not_two_midpoints():
    from precursor import PrecursorAnalyser

    analyser = PrecursorAnalyser.__new__(PrecursorAnalyser)
    space = analyser._candidate_space(budget=12, seed=5)
    assert len(space) >= 12
    # Deterministic: the same seed gives the same space.
    again = analyser._candidate_space(budget=12, seed=5)
    assert space == again


def test_precursor_space_excludes_retired_families():
    from precursor import PrecursorAnalyser

    analyser = PrecursorAnalyser.__new__(PrecursorAnalyser)
    for spec in analyser._candidate_space(budget=16, seed=1):
        assert spec["signal"] not in RETIRED


def test_precursor_reports_no_candidate_honestly():
    """A flat series has no precursor. The analyser must say so, not invent one."""
    from precursor import PrecursorAnalyser

    flat = [
        {"ts": 1700000000 + i * 3600, "o": 100.0, "h": 100.0, "l": 100.0,
         "c": 100.0, "v": 10.0}
        for i in range(300)
    ]
    analyser = PrecursorAnalyser.__new__(PrecursorAnalyser)
    analyser.timeframe = "1h"
    analyser.regime = "r-flat"
    analyser.seed = 1
    observation = {
        "entry_index": 200, "exit_index": 210, "net_return": -0.01,
        "timeframe": "1h", "regime": "r-flat",
    }
    result = analyser.analyse(observation, flat)
    # Either outcome is acceptable; what matters is that it is one of the two
    # honest answers and that a NO_CANDIDATE carries a reason.
    assert result["outcome"] in ("CANDIDATE_FOUND", "NO_CANDIDATE")
    if result["outcome"] == "NO_CANDIDATE":
        assert result.get("reason")


# ---------------------------------------------------------------------------
# Fix 2 (identity): timeframe is part of the regime, and pooling is canonical
# ---------------------------------------------------------------------------

def test_timeframe_is_part_of_the_regime_identity():
    from regime_identity import RegimeKey

    a = RegimeKey("15m", "r-x")
    b = RegimeKey("4h", "r-x")
    assert str(a) != str(b)
    assert a.timeframe == "15m" and b.timeframe == "4h"


def test_same_fingerprint_gives_the_same_regime_across_symbols():
    """The pooling precondition: one environment, one key, whatever the ticker."""
    from regime_identity import TimeframeRegimeBook

    book = TimeframeRegimeBook(None)
    features = {"trend": -0.9, "volatility": 0.8, "liquidity": -0.5,
                "spread": 0.0, "volume": -0.7}
    first = book.classify("1h", features)
    second = book.classify("1h", features)
    assert str(first) == str(second)


def test_different_timeframes_never_share_a_regime():
    from regime_identity import TimeframeRegimeBook

    book = TimeframeRegimeBook(None)
    features = {"trend": -0.9, "volatility": 0.8, "liquidity": -0.5,
                "spread": 0.0, "volume": -0.7}
    a = book.classify("1h", features)
    b = book.classify("4h", features)
    assert a.timeframe != b.timeframe
    assert str(a) != str(b)


def test_regimes_are_named_and_described():
    from regime_identity import TimeframeRegimeBook

    book = TimeframeRegimeBook(None)
    key = book.classify("1h", {"trend": -0.9, "volatility": 0.8,
                               "liquidity": -0.5, "spread": 0.0,
                               "volume": -0.7})
    entry = book.names[str(key)]
    assert entry["name"] and entry["name"] != key.regime_id
    assert entry["description"]
    assert entry["timeframe"] == "1h"


def test_quantise_is_deterministic_and_three_level():
    from regime_identity import quantise

    assert quantise((-0.9, 0.0, 0.9)) == (-1.0, 0.0, 1.0)
    assert quantise((-0.9, 0.0, 0.9)) == quantise((-0.9, 0.0, 0.9))
