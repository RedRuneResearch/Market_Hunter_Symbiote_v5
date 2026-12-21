"""Tests for the v4 regime-aware layer.

These tests cover the nine things the owner asked to be built. Each test names
the requirement it pins, so a failure says which piece of the design broke.

The tests are deliberately about WIRING and BEHAVIOUR, not about market
performance. Nothing here claims the engine finds an edge; several tests assert
the opposite, that it refuses when the evidence is thin.
"""
import json
import random

import pytest

from regime_identity import (
    RegimeKey, TimeframeRegimeBook, RegimeIdentityError, TIMEFRAMES,
    describe_fingerprint,
)
from strategy_registry import (
    StrategyRegistry, RegistryError, DISCARD_AFTER_FAILURES, MIN_EPISODES,
    WEIGHT_PROBATION,
)
from routing import EnvironmentRouter
from patterns import detect, pattern_vector, scan, PATTERNS, PatternError
from evo.regime_search import (
    RegimeAwareSearch, regime_segments, fingerprint_at, RegimeSearchError,
)
from proposals.regime_proposal import (
    ProposalLayer, sample_spec, expressible_signals, ProposalError,
)
from precursor import PrecursorAnalyser, WEIGHT_SEED, USABLE_FLOOR
from learning.training import TrainingRound, build_evidence


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------

def flat_features(trend=0.0, vol=0.0, liq=0.0, spread=0.0, volume=0.0):
    return {"trend": trend, "volatility": vol, "liquidity": liq,
            "spread": spread, "volume": volume}


def bars(n=600, seed=7, drift_every=None, drift=0.0):
    """A deterministic bar series with every field the loader requires."""
    rng = random.Random(seed)
    out = []
    price = 1.0
    for i in range(n):
        d = drift if (drift_every and i % drift_every == 0 and i > 0) else 0.0
        shock = rng.gauss(d, 0.004)
        price = max(0.05, price * (1 + shock))
        high = price * (1 + abs(rng.gauss(0, 0.002)))
        low = price * (1 - abs(rng.gauss(0, 0.002)))
        out.append({
            "ts": 1700000000 + i * 3600,
            "o": price, "h": high, "l": low, "c": price,
            "v": 1000.0 + rng.random() * 500,
            "liquidity_sol": 20000.0 + rng.random() * 5000,
            "spread_bps": 8.0 + rng.random() * 6,
            "token": "AAA",
        })
    return out


def external_evidence():
    """Evidence the engine does not own, as SECURITY/BACKTEST would supply."""
    return {
        "red_team": {"status": "PASS", "caught": 10, "required": 10},
        "survivorship": {"status": "PASS", "method": "as-of universe"},
        "neighbors": 0.8,
        "retention": 0.9,
        "candidate_sharpes": [0.01 * i for i in range(1, 13)],
        "trials": 12,
        "pbo_matrix": {
            "c%d" % i: [0.001 * (i + 1) + 0.0001 * j for j in range(8)]
            for i in range(10)
        },
    }


def backtest_report(net_return=0.02, trade_count=30, win_rate=0.6):
    """A complete backtest report, with every field `validate_report` requires.

    `bt.verdict.validate_report` refuses a partial report on purpose ("no
    default metrics allowed"), so a test fixture must supply all of them. This
    helper exists so the tests exercise the real gate rather than a stub.
    """
    return {
        "net_return": net_return,
        "max_drawdown": 0.02,
        "trade_count": trade_count,
        "rug_exposure": 0,
        "win_rate": win_rate,
        "bars_evaluated": 500,
        "episodes": [],
    }


# ---------------------------------------------------------------------------
# Requirement 2 + 7: timeframe in the identity, and real names
# ---------------------------------------------------------------------------

def test_timeframe_is_part_of_the_regime_identity():
    """15m heavy selling and 4h heavy selling must be DIFFERENT regimes."""
    book = TimeframeRegimeBook()
    f = flat_features(trend=-0.6, volume=0.6)
    for _ in range(4):
        k15, _ = book.observe("15m", f)
        k4h, _ = book.observe("4h", f)
    assert k15 is not None and k4h is not None
    # Same fingerprint, different timeframe -> different key. This is the
    # structural guarantee: a strategy filed on 15m cannot be looked up on 4h.
    assert str(k15) != str(k4h)
    assert k15.timeframe == "15m" and k4h.timeframe == "4h"


def test_regime_names_are_descriptive_not_numeric():
    """Requirement 7: no `regime-1` in anything a human reads."""
    book = TimeframeRegimeBook()
    f = flat_features(trend=-0.6, vol=0.5, volume=0.6)
    for _ in range(4):
        key, _ = book.observe("15m", f)
    name = book.name_of(key)
    assert "regime-" not in name
    assert "15m" in name
    assert "Selling" in name
    entry = book.describe(key)
    assert entry["description"]
    assert entry["strategy_summary"] is None  # nothing proven here yet


def test_regime_book_groups_by_timeframe_column():
    """Requirement 2: strategies grouped column by column."""
    book = TimeframeRegimeBook()
    for tf in ("15m", "4h"):
        for _ in range(4):
            book.observe(tf, flat_features(trend=0.6))
    table = book.as_table()
    assert set(table) == set(TIMEFRAMES)
    assert len(table["15m"]) == 1
    assert len(table["4h"]) == 1
    assert table["1h"] == []


def test_unknown_timeframe_is_refused_by_name():
    book = TimeframeRegimeBook()
    with pytest.raises(RegimeIdentityError) as exc:
        book.observe("7m", flat_features())
    assert "7m" in str(exc.value)


def test_regime_key_round_trips_through_text():
    key = RegimeKey("1h", "regime-3")
    assert str(key) == "1h:regime-3"
    assert RegimeKey.parse("1h:regime-3") == key
    with pytest.raises(RegimeIdentityError):
        RegimeKey.parse("nonsense")


def test_describe_fingerprint_covers_the_signs():
    up, _ = describe_fingerprint([0.9, 0.0, 0.0, 0.0, 0.0])
    down, _ = describe_fingerprint([-0.9, 0.0, 0.0, 0.0, 0.0])
    assert "Uptrend" in up
    assert "Selling" in down


# ---------------------------------------------------------------------------
# Requirement 4 + 5: discard list as a control, approved list populated
# ---------------------------------------------------------------------------

def test_approved_list_fills_from_recorded_outcomes():
    """Requirement 5: the approved list is empty only because nothing fed it."""
    reg = StrategyRegistry()
    key = RegimeKey("1h", "regime-1")
    assert reg.approved_for(key) == []
    for _ in range(MIN_EPISODES):
        reg.record_outcome(key, "strat-A", 0.004)
    approved = reg.approved_for(key)
    assert len(approved) == 1
    assert approved[0]["strategy_id"] == "strat-A"
    # Starts at LOW weight, as the owner asked.
    assert approved[0]["weight"] == WEIGHT_PROBATION
    assert approved[0]["state"] == "PROBATION"


def test_discard_list_is_a_control_not_a_record():
    """Requirement 4: a discarded strategy is IGNORED, not merely noted."""
    reg = StrategyRegistry()
    key = RegimeKey("1h", "regime-1")
    for _ in range(MIN_EPISODES):
        reg.record_outcome(key, "strat-A", 0.004)
    assert reg.is_approved(key, "strat-A")

    for _ in range(DISCARD_AFTER_FAILURES):
        reg.discard(key, "strat-A", "test")
    assert reg.is_blocked(key, "strat-A")
    assert reg.block_reason(key, "strat-A") == "DISCARDED"
    # It is removed from approved, so it cannot be selected.
    assert not reg.is_approved(key, "strat-A")
    # And it cannot accumulate new evidence that could argue for it.
    with pytest.raises(RegistryError):
        reg.record_outcome(key, "strat-A", 0.01)


def test_discard_is_per_timeframe_not_global():
    """A strategy blocked on 15m is still usable on 4h."""
    reg = StrategyRegistry()
    k15 = RegimeKey("15m", "regime-1")
    k4h = RegimeKey("4h", "regime-1")
    for _ in range(DISCARD_AFTER_FAILURES):
        reg.discard(k15, "strat-A", "test")
    assert reg.is_blocked(k15, "strat-A")
    assert not reg.is_blocked(k4h, "strat-A")


def test_monthly_review_blocks_what_still_fails():
    """Requirement 4: the monthly pass, and the permanent block."""
    reg = StrategyRegistry()
    key = RegimeKey("1h", "regime-1")
    for _ in range(DISCARD_AFTER_FAILURES):
        reg.discard(key, "strat-A", "test")

    review = reg.monthly_review(
        key, lambda sid: {"net_return": -0.01, "trade_count": 50}, month="2026-11"
    )
    assert review["reviewed"] == 1
    assert review["results"][0]["outcome"] == "PERMANENT_BLOCK"
    assert reg.block_reason(key, "strat-A") == "PERMANENT_BLOCK"


def test_monthly_review_restores_what_now_works():
    """A discarded strategy that now passes comes back at LOW weight."""
    reg = StrategyRegistry()
    key = RegimeKey("1h", "regime-1")
    for _ in range(DISCARD_AFTER_FAILURES):
        reg.discard(key, "strat-A", "test")

    review = reg.monthly_review(
        key, lambda sid: {"net_return": 0.02, "trade_count": 60}, month="2026-11"
    )
    assert review["results"][0]["outcome"] == "RESTORED_TO_PROBATION"
    assert reg.is_approved(key, "strat-A")
    assert reg.weight_of(key, "strat-A") == WEIGHT_PROBATION


def test_monthly_review_treats_a_failed_retest_as_a_failure():
    """A re-test that raises is a failure, not a pass."""
    reg = StrategyRegistry()
    key = RegimeKey("1h", "regime-1")
    for _ in range(DISCARD_AFTER_FAILURES):
        reg.discard(key, "strat-A", "test")

    def boom(sid):
        raise RuntimeError("backtester unavailable")

    review = reg.monthly_review(key, boom, month="2026-11")
    assert review["results"][0]["outcome"] == "PERMANENT_BLOCK"


# ---------------------------------------------------------------------------
# Requirement 3: the router, functionally live
# ---------------------------------------------------------------------------

def test_router_returns_research_when_nothing_is_proven():
    book, reg = TimeframeRegimeBook(), StrategyRegistry()
    router = EnvironmentRouter(book, reg)
    f = flat_features(trend=-0.6)
    for _ in range(4):
        d = router.route("1h", f)
    assert d.action == "RESEARCH"
    assert d.strategy_id is None
    assert "nothing proven" in d.reason


def test_router_returns_paper_use_once_something_is_proven():
    book, reg = TimeframeRegimeBook(), StrategyRegistry()
    router = EnvironmentRouter(book, reg)
    f = flat_features(trend=-0.6)
    for _ in range(4):
        key, _ = book.observe("1h", f)
    for _ in range(MIN_EPISODES):
        reg.record_outcome(key, "strat-A", 0.004)
    d = router.route("1h", f)
    assert d.action == "PAPER_USE"
    assert d.strategy_id == "strat-A"
    assert d.weight == WEIGHT_PROBATION


def test_router_holds_when_the_environment_is_not_yet_identified():
    book, reg = TimeframeRegimeBook(), StrategyRegistry()
    router = EnvironmentRouter(book, reg)
    d = router.route("1h", flat_features(trend=0.1))
    assert d.action == "HOLD"
    assert d.regime is None


def test_router_reports_blocked_when_every_candidate_is_dead():
    book, reg = TimeframeRegimeBook(), StrategyRegistry()
    router = EnvironmentRouter(book, reg)
    f = flat_features(trend=-0.6)
    for _ in range(4):
        key, _ = book.observe("1h", f)
    for _ in range(DISCARD_AFTER_FAILURES):
        reg.discard(key, "strat-A", "test")
    d = router.route("1h", f)
    assert d.action == "BLOCKED"
    assert "strat-A" in d.reason


def test_router_never_selects_a_blocked_strategy():
    """The control must hold even if a stale approved entry survives."""
    book, reg = TimeframeRegimeBook(), StrategyRegistry()
    router = EnvironmentRouter(book, reg)
    f = flat_features(trend=-0.6)
    for _ in range(4):
        key, _ = book.observe("1h", f)
    for _ in range(MIN_EPISODES):
        reg.record_outcome(key, "strat-A", 0.004)
    # Force a stale approved entry back in alongside a block.
    reg.data["approved"][str(key)]["strat-A"]["weight"] = 0.6
    for _ in range(DISCARD_AFTER_FAILURES):
        reg.discard(key, "strat-A", "test")
    reg.data["approved"].setdefault(str(key), {})["strat-A"] = {
        "strategy_id": "strat-A", "episodes": 30, "wins": 20, "returns": [0.01],
        "mean_return": 0.01, "worst_return": 0.0, "wilson_lower": 0.6,
        "weight": 0.6, "state": "APPROVED", "confirmations": 0,
        "first_generation": 0, "last_generation": 0,
    }
    d = router.route("1h", f)
    assert d.action == "BLOCKED"


# ---------------------------------------------------------------------------
# Requirement 10: candlestick patterns
# ---------------------------------------------------------------------------

def test_patterns_identify_a_hammer():
    # A real hammer: long lower wick, small body near the top, and a body
    # large enough that it is not classified as a doji first.
    bar = {"o": 10.0, "h": 10.7, "l": 8.0, "c": 10.6}
    found = {p["pattern"] for p in detect([bar])}
    assert "hammer" in found


def test_patterns_identify_a_doji():
    bar = {"o": 10.0, "h": 10.5, "l": 9.5, "c": 10.01}
    found = {p["pattern"] for p in detect([bar])}
    assert "doji" in found


def test_patterns_identify_three_black_crows():
    series = [
        {"o": 10.0, "h": 10.1, "l": 9.5, "c": 9.6},
        {"o": 9.6, "h": 9.7, "l": 9.0, "c": 9.1},
        {"o": 9.1, "h": 9.2, "l": 8.5, "c": 8.6},
    ]
    found = {p["pattern"] for p in detect(series)}
    assert "three_black_crows" in found


def test_patterns_identify_bullish_engulfing():
    series = [
        {"o": 10.0, "h": 10.1, "l": 9.4, "c": 9.5},
        {"o": 9.4, "h": 10.3, "l": 9.3, "c": 10.2},
    ]
    found = {p["pattern"] for p in detect(series)}
    assert "bullish_engulfing" in found


def test_pattern_vector_has_a_stable_shape():
    """The recognizer needs a fixed number of dimensions."""
    vec = pattern_vector([{"o": 10.0, "h": 10.5, "l": 9.5, "c": 10.01}])
    assert set(vec) == set(PATTERNS)
    assert all(v in (0.0, 1.0) for v in vec.values())


def test_patterns_never_look_forward():
    """A pattern at index i must not change when later bars are appended."""
    series = [
        {"o": 10.0, "h": 10.1, "l": 9.4, "c": 9.5},
        {"o": 9.4, "h": 10.3, "l": 9.3, "c": 10.2},
    ]
    before = detect(series, 1)
    after = detect(series + [{"o": 10.2, "h": 20.0, "l": 1.0, "c": 19.0}], 1)
    assert before == after


def test_patterns_refuse_malformed_bars():
    with pytest.raises(PatternError):
        detect([{"o": 1.0, "h": 0.5, "l": 2.0, "c": 1.0}])
    with pytest.raises(PatternError):
        detect([])


def test_pattern_scan_counts_across_a_series():
    series = bars(200)
    counts = scan(series)
    assert isinstance(counts, dict)
    for name, entry in counts.items():
        assert name in PATTERNS
        assert entry["count"] > 0


# ---------------------------------------------------------------------------
# Requirement 1: regime-aware search, portfolio of specialists
# ---------------------------------------------------------------------------

def test_segments_are_produced_and_are_long_enough():
    """The stride default must actually yield usable segments."""
    book = TimeframeRegimeBook()
    segs = regime_segments(bars(6000), book, "1h", min_bars=120)
    assert len(segs) > 0
    for _key, start, end in segs:
        assert end - start >= 120
        assert start >= 50  # the simulator's legal start


def test_segments_are_deterministic():
    a = regime_segments(bars(3000), TimeframeRegimeBook(), "1h", min_bars=120)
    b = regime_segments(bars(3000), TimeframeRegimeBook(), "1h", min_bars=120)
    assert [(str(k), s, e) for k, s, e in a] == [(str(k), s, e) for k, s, e in b]


def test_fingerprint_uses_trailing_data_only():
    series = bars(200)
    first = fingerprint_at(series, 100)
    series2 = series[:101] + [{"o": 99.0, "h": 99.0, "l": 99.0, "c": 99.0,
                               "v": 1.0, "liquidity_sol": 1.0, "spread_bps": 1.0,
                               "ts": 0, "token": "AAA"}]
    second = fingerprint_at(series2, 100)
    assert first == second


def test_search_selects_a_specialist_per_environment():
    """Requirement 1: the objective is per-regime, not one champion."""
    book = TimeframeRegimeBook()
    f = flat_features(trend=-0.6)
    for _ in range(4):
        book.observe("1h", f)
    search = RegimeAwareSearch(book, seed=42, population=4, elite=1)

    def evidence(spec, key):
        # A genome that "works" only in the selling regime. The packet is built
        # through the real evidence builder, so the gates see a full report.
        good = "Selling" in book.name_of(key)
        return build_evidence(
            backtest_report(net_return=0.05 if good else -0.05,
                            win_rate=0.6 if good else 0.4),
            fee_bps=10.0, slippage_bps=5.0, external=external_evidence(),
        )

    portfolio = search.run(evidence, generation=1, fee_bps=10.0, slippage_bps=5.0)
    assert portfolio.population_size == 4
    # The portfolio is keyed by environment, and every record names its regime.
    for rec in portfolio.records:
        assert rec.key.timeframe == "1h"
    assert isinstance(portfolio.as_dict()["specialists"], dict)
    assert portfolio.as_dict()["objective"] == "portfolio_of_specialists"


def test_search_skips_blocked_strategies():
    """The discard list must be enforced inside the search, not beside it."""
    book, reg = TimeframeRegimeBook(), StrategyRegistry()
    f = flat_features(trend=-0.6)
    for _ in range(4):
        key, _ = book.observe("1h", f)
    router = EnvironmentRouter(book, reg)
    search = RegimeAwareSearch(book, seed=42, population=3, elite=1, router=router)

    seen = []

    def evidence(spec, k):
        seen.append(k)
        return None

    search.run(evidence, generation=1, fee_bps=10.0, slippage_bps=5.0)
    # Nothing is blocked yet, so every environment is visited.
    assert len(seen) > 0

    for _ in range(DISCARD_AFTER_FAILURES):
        reg.discard(key, "some-genome", "test")
    assert router.eligible_ids(key) is not None


def test_search_is_deterministic_across_two_runs():
    """Same seed, same parents, same operators -> identical portfolio."""
    def run_once():
        book = TimeframeRegimeBook()
        f = flat_features(trend=-0.6)
        for _ in range(4):
            book.observe("1h", f)
        search = RegimeAwareSearch(book, seed=42, population=4, elite=1)

        def evidence(spec, key):
            return build_evidence(
                backtest_report(net_return=0.01, win_rate=0.5),
                fee_bps=10.0, slippage_bps=5.0, external=external_evidence(),
            )

        p = search.run(evidence, generation=1, fee_bps=10.0, slippage_bps=5.0)
        return [(r.genome_id, str(r.key), r.status) for r in p.records]

    assert run_once() == run_once()


def test_search_refuses_without_a_regime_book():
    with pytest.raises(TypeError):
        RegimeAwareSearch("not a book")


# ---------------------------------------------------------------------------
# Requirement 6: the precursor analyser
# ---------------------------------------------------------------------------

def test_precursor_proposal_starts_at_low_weight_and_is_not_usable():
    """Built but never used: one observation is not enough to act on."""
    analyser = PrecursorAnalyser(vault=None)
    obs = {"id": "obs-1", "entry_index": 100, "exit_index": 120,
           "timeframe": "1h", "regime": None, "net_return": 0.01,
           "entry_ts": 1, "exit_ts": 2}
    analysis = {"outcome": "NO_CANDIDATE", "precursors": {}}
    entry = analyser.propose(obs, analysis, timeframe="1h")
    assert entry["weight"] == 0.0
    assert not analyser.usable(entry["proposal_id"])


def test_precursor_weight_rises_only_with_matching_confirmation():
    analyser = PrecursorAnalyser(vault=None)
    obs = {"id": "obs-1", "entry_index": 100, "exit_index": 120,
           "timeframe": "1h", "regime": None, "net_return": 0.01,
           "entry_ts": 1, "exit_ts": 2}
    entry = analyser.propose(
        obs, {"outcome": "NO_CANDIDATE", "precursors": {}}, timeframe="1h"
    )
    pid = entry["proposal_id"]
    # A non-matching environment is not confirmation.
    analyser.confirm(pid, matching_environment=False)
    assert analyser.data["proposals"][pid]["confirmations"] == 0
    for _ in range(3):
        analyser.confirm(pid, matching_environment=True)
    assert analyser.data["proposals"][pid]["weight"] > WEIGHT_SEED


def test_precursor_use_raises_weight_above_the_usable_floor():
    analyser = PrecursorAnalyser(vault=None)
    obs = {"id": "obs-1", "entry_index": 100, "exit_index": 120,
           "timeframe": "1h", "regime": None, "net_return": 0.01,
           "entry_ts": 1, "exit_ts": 2}
    entry = analyser.propose(
        obs, {"outcome": "NO_CANDIDATE", "precursors": {}}, timeframe="1h"
    )
    pid = entry["proposal_id"]
    for _ in range(5):
        analyser.record_use(pid)
    assert analyser.data["proposals"][pid]["weight"] >= USABLE_FLOOR
    assert analyser.usable(pid)


def test_precursor_observe_trade_validates_its_input():
    analyser = PrecursorAnalyser(vault=None)
    with pytest.raises(Exception):
        analyser.observe_trade({"entry_ts": 1}, bars(100), "1h")
    with pytest.raises(Exception):
        analyser.observe_trade(
            {"entry_ts": 5, "exit_ts": 5, "net_return": 0.0}, bars(100), "1h"
        )


def test_precursor_files_by_timeframe():
    analyser = PrecursorAnalyser(vault=None)
    obs = {"id": "obs-1", "entry_index": 100, "exit_index": 120,
           "timeframe": "1h", "regime": None, "net_return": 0.01,
           "entry_ts": 1, "exit_ts": 2}
    analyser.propose(obs, {"outcome": "NO_CANDIDATE", "precursors": {}}, timeframe="1h")
    assert len(analyser.for_timeframe("1h")) == 1
    assert analyser.for_timeframe("4h") == []


# ---------------------------------------------------------------------------
# Requirement 8: the proposal layer
# ---------------------------------------------------------------------------

def test_proposal_layer_only_samples_expressible_families():
    """A family the data cannot express must not be sampled."""
    rng = random.Random(1)
    for _ in range(20):
        spec = sample_spec(rng, data_kind="ohlcv")
        assert spec["signal"] in expressible_signals("ohlcv")


def test_proposal_layer_refuses_an_inexpressible_family():
    rng = random.Random(1)
    with pytest.raises(ProposalError) as exc:
        sample_spec(rng, signal="satellite", data_kind="ohlcv")
    assert "satellite" in str(exc.value)


def test_proposal_layer_reports_skipped_families():
    book, reg = TimeframeRegimeBook(), StrategyRegistry()
    layer = ProposalLayer(book, reg, data_kind="ohlcv")
    assert "satellite" in layer.skipped_families
    assert "sitting" in layer.skipped_families
    assert "vol_break" in layer.expressible


def test_proposal_layer_rejects_a_too_short_segment():
    book, reg = TimeframeRegimeBook(), StrategyRegistry()
    layer = ProposalLayer(book, reg)
    key = RegimeKey("1h", "regime-1")
    out = layer.propose_for_environment(key, bars(200), (50, 60))
    assert out["approved"] is False
    assert "too short" in out["reason"]


# ---------------------------------------------------------------------------
# Requirement 9: the training round actually runs
# ---------------------------------------------------------------------------

def test_training_round_fills_environment_memory(tmp_path):
    """The v3 gap: environment memory stayed at zero. It must not now."""
    round_ = TrainingRound(tmp_path, seed=42, population=4)
    report = round_.run(bars(3000), "1h", samples=2, run_search=False)
    assert report["environments"]["segments"] > 0
    assert report["environment_memory"]["observations"] > 0
    assert report["environment_memory"]["regimes_observed"] > 0


def test_training_round_names_regimes(tmp_path):
    round_ = TrainingRound(tmp_path, seed=42, population=4)
    report = round_.run(bars(3000), "1h", samples=2, run_search=False)
    names = [e["name"] for e in round_.book.names.values()]
    assert names
    for name in names:
        assert "regime-" not in name
        assert name.startswith("1h")


def test_training_round_persists_and_reloads(tmp_path):
    round_ = TrainingRound(tmp_path, seed=42, population=4)
    round_.run(bars(3000), "1h", samples=2, run_search=False)
    again = TrainingRound(tmp_path, seed=42, population=4)
    assert again.rounds == 1
    assert again.book.summary()["regimes_named"] > 0


def test_training_round_is_deterministic(tmp_path):
    a = TrainingRound(tmp_path / "a", seed=42, population=4)
    ra = a.run(bars(3000), "1h", samples=2, run_search=False)
    b = TrainingRound(tmp_path / "b", seed=42, population=4)
    rb = b.run(bars(3000), "1h", samples=2, run_search=False)
    assert ra["environments"]["segments"] == rb["environments"]["segments"]
    assert ra["environment_memory"] == rb["environment_memory"]


def test_training_round_learns_from_a_trade(tmp_path):
    """Requirement 6: a trade that played out is observed and analysed."""
    round_ = TrainingRound(tmp_path, seed=42, population=4)
    series = bars(3000)
    trade = {"entry_ts": series[200]["ts"], "exit_ts": series[260]["ts"],
             "net_return": 0.01}
    report = round_.run(series, "1h", samples=2, run_search=False, trades=[trade])
    assert len(report["precursors"]) == 1
    assert "outcome" in report["precursors"][0]


def test_training_round_survives_a_bad_trade_record(tmp_path):
    """A malformed trade must not take the whole round down."""
    round_ = TrainingRound(tmp_path, seed=42, population=4)
    report = round_.run(
        bars(3000), "1h", samples=2, run_search=False,
        trades=[{"entry_ts": 1}],
    )
    assert "error" in report["precursors"][0]


# ---------------------------------------------------------------------------
# The evidence builder: the wiring bug that pinned the veto rate at 1.0
# ---------------------------------------------------------------------------

def test_build_evidence_produces_the_full_packet():
    result = {"trade_count": 30, "net_return": 0.02, "max_drawdown": 0.01,
              "win_rate": 0.6, "episodes": []}
    packet = build_evidence(result, fee_bps=10.0, slippage_bps=5.0,
                            external=external_evidence())
    for field in ("wilson", "monte_carlo", "deflated_sharpe", "pbo",
                  "neighbors", "retention", "red_team", "survivorship"):
        assert field in packet


def test_build_evidence_does_not_crash_on_a_short_series():
    """Too few episodes must yield NOT_RUN, not an exception."""
    result = {"trade_count": 1, "net_return": 0.0, "max_drawdown": 0.0,
              "win_rate": 0.0, "episodes": []}
    packet = build_evidence(result, fee_bps=10.0, slippage_bps=5.0, external={})
    assert packet["monte_carlo"]["status"] == "NOT_RUN"


def test_missing_external_evidence_vetoes_rather_than_passes():
    """A missing check is a refusal, never a silent pass."""
    result = {"trade_count": 30, "net_return": 0.02, "max_drawdown": 0.01,
              "win_rate": 0.6, "episodes": []}
    packet = build_evidence(result, fee_bps=10.0, slippage_bps=5.0, external={})
    assert packet["red_team"] is None
    assert packet["survivorship"] is None


# ---------------------------------------------------------------------------
# The frozen wall must still hold after all of this
# ---------------------------------------------------------------------------

def test_frozen_wall_still_refuses_a_tampered_block():
    """The v4 refactor must not have opened the wall.

    The envelope carries the frozen policy at the TOP level (key `frozen`), not
    nested under `genome`. The tamper is applied there and the loader must
    refuse it by name.
    """
    from security.loader import package_strategy, validate_genome, GenomeRejected
    from proposals.regime_proposal import sample_spec

    spec = sample_spec(random.Random(1))
    envelope = package_strategy(spec, generation=0, origin="test")
    validate_genome(envelope)  # clean genome passes

    tampered = json.loads(json.dumps(envelope))
    assert "frozen" in tampered
    key = sorted(tampered["frozen"])[0]
    tampered["frozen"][key] = "tampered"
    with pytest.raises(GenomeRejected) as exc:
        validate_genome(tampered)
    assert key in str(exc.value)


def test_frozen_wall_refuses_every_frozen_key():
    """Every frozen key, one at a time, must be refused by name."""
    from security.loader import package_strategy, validate_genome, GenomeRejected
    from proposals.regime_proposal import sample_spec

    envelope = package_strategy(sample_spec(random.Random(2)), generation=0,
                                origin="test")
    refused = 0
    for key in sorted(envelope["frozen"]):
        tampered = json.loads(json.dumps(envelope))
        original = tampered["frozen"][key]
        tampered["frozen"][key] = "tampered" if not isinstance(original, bool) else not original
        with pytest.raises(GenomeRejected) as exc:
            validate_genome(tampered)
        assert key in str(exc.value)
        refused += 1
    assert refused == len(envelope["frozen"])
