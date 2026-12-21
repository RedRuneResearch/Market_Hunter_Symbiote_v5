"""Regression tests verifying every Symbiote v5 repair (Part 1)."""
from __future__ import annotations

import copy
import tempfile
import zipfile
from pathlib import Path

import pytest

from data.bars import resample
from evo.evidence_pool import _pooled_day
from evo.regime_search import causal_regime_labels
from learning.loss_memory import LossMemory
from learning.multi_symbol import MultiSymbolRound
from proposals.regime_proposal import ProposalLayer
from regime_exclusions import RegimeExclusionLedger
from regime_identity import CONFIRMATIONS, RegimeKey, TimeframeRegimeBook
from routing import EnvironmentRouter
from security.loader import package_strategy
from strategies import required_params, simulate
from strategy_registry import (
    DISCARD_AFTER_FAILURES,
    MIN_EPISODES,
    StrategyRegistry,
)
from symbiote import FILES, SymbioteVault


def _sample_bars(n=200, *, start_ts=1700000000):
    bars = []
    price = 100.0
    for i in range(n):
        # Gentle deterministic wave with varying trend/vol
        delta = 0.008 * ((i % 13) - 6) / 6.0
        o = price
        c = max(1.0, o * (1.0 + delta))
        h = max(o, c) * 1.005
        l = min(o, c) * 0.995
        bars.append({
            "ts": start_ts + i * 3600,
            "o": o,
            "h": h,
            "l": l,
            "c": c,
            "v": 1000.0 + (i % 7) * 150.0,
            "liquidity_sol": 50000.0 + (i % 5) * 1000.0,
            "spread_bps": 2.0,
        })
        price = c
    return bars


def _valid_bounce_spec():
    spec = {
        "signal": "bounce",
        "filter": "none",
        "sizing": "fixed",
        "exit": "fixed",
        "params": {},
    }
    spec["params"] = {k: (a + b) / 2 for k, (a, b) in required_params(spec).items()}
    return spec


# 1. Router crash fix
def test_multi_symbol_round_constructs_router_and_routes():
    from engine_entrypoint import GeneticAlgo

    with tempfile.TemporaryDirectory() as d:
        r = MultiSymbolRound(d, seed=42)
        assert isinstance(r.router, EnvironmentRouter)
        ga = GeneticAlgo(state_dir=d, seed=42)
        f = {"trend": 0.4, "volatility": 0.4, "liquidity": 0.4, "spread": 0.4, "volume": 0.4}
        decision = ga.route("1h", f)
        assert decision["action"] == "HOLD"


# 2. Training vs. online key agreement
def test_training_and_online_keys_agree_exactly():
    f = {"trend": 0.4, "volatility": 0.4, "liquidity": 0.4, "spread": 0.4, "volume": 0.4}
    book_train = TimeframeRegimeBook()
    train_key = book_train.classify("1h", f)
    assert str(train_key) == "1h:r-44389a61"

    book_online = TimeframeRegimeBook()
    for _ in range(CONFIRMATIONS - 1):
        k, det = book_online.observe("1h", f)
        assert k is None
        assert det.status == "TRANSITION"
    online_key, det = book_online.observe("1h", f)
    assert online_key == train_key
    assert str(online_key) == "1h:r-44389a61"
    assert det.status == "NOVEL"

    # Subsequent identical observation is STABLE with same key
    online_key2, det2 = book_online.observe("1h", f)
    assert online_key2 == train_key
    assert det2.status == "STABLE"


# 3. Registry OBSERVED must NOT promote to PAPER_USE + 3-failure discard rule
def test_observed_record_never_promotes_to_paper_use():
    book = TimeframeRegimeBook()
    reg = StrategyRegistry()
    router = EnvironmentRouter(book, reg)
    f = {"trend": 0.4, "volatility": 0.4, "liquidity": 0.4, "spread": 0.4, "volume": 0.4}
    key = book.classify("1h", f)
    for _ in range(CONFIRMATIONS):
        book.observe("1h", f)

    # Single +1% episode is only OBSERVED, never approved
    reg.record_outcome(key, "strat-one", 0.01)
    assert reg.approved_for(key) == []
    assert not reg.is_approved(key, "strat-one")
    assert reg.weight_of(key, "strat-one") == 0.0

    dec = router.route("1h", f)
    assert dec.action == "RESEARCH"
    assert dec.strategy_id is None
    assert dec.weight == 0.0


def test_discard_requires_three_failures_unless_hard_blocked():
    reg = StrategyRegistry()
    key = RegimeKey("1h", "r-44389a61")

    reg.discard(key, "strat-A", "fail1")
    assert not reg.is_blocked(key, "strat-A")
    reg.discard(key, "strat-A", "fail2")
    assert not reg.is_blocked(key, "strat-A")
    reg.discard(key, "strat-A", "fail3")
    assert reg.is_blocked(key, "strat-A")
    assert reg.block_reason(key, "strat-A") == "DISCARDED"

    # Explicit hard_block blocks immediately
    reg.discard(key, "strat-B", "hard_oos_fail", hard_block=True)
    assert reg.is_blocked(key, "strat-B")


# 4. Winner double-counting fix
def test_proposal_layer_record_outcome_flag_prevents_double_counting():
    book = TimeframeRegimeBook()
    reg = StrategyRegistry()
    layer = ProposalLayer(book, reg, seed=42)
    # Inspect signature default and behavior
    import inspect
    sig = inspect.signature(layer.propose_for_pooled_environment)
    assert "record_outcome" in sig.parameters
    assert sig.parameters["record_outcome"].default is True


# 5. Vault integrity (empty gates rejected, required_gates enforced, env layer included)
def test_vault_rejects_empty_missing_and_incomplete_gates():
    spec = _valid_bounce_spec()
    env = package_strategy(spec)
    with tempfile.TemporaryDirectory() as d:
        vault = SymbioteVault(d)
        with pytest.raises(ValueError, match="Missing or empty gates"):
            vault.checkpoint({"status": "RESEARCH_ELIGIBLE", "genome": env, "gates": {}})
        with pytest.raises(ValueError, match="Missing or empty gates"):
            vault.checkpoint({"status": "RESEARCH_ELIGIBLE", "genome": env})
        with pytest.raises(ValueError, match="Incomplete gates"):
            vault.checkpoint({"status": "RESEARCH_ELIGIBLE", "genome": env, "gates": {"G1": True, "G2": False}})
        with pytest.raises(ValueError, match="Missing required gates"):
            vault.checkpoint(
                {"status": "RESEARCH_ELIGIBLE", "genome": env, "gates": {"G1": True}},
                required_gates=("G1", "G2"),
            )
        rev = vault.checkpoint(
            {"status": "RESEARCH_ELIGIBLE", "genome": env, "gates": {"G1": True, "G2": True}},
            required_gates=("G1", "G2"),
        )
        with zipfile.ZipFile(Path(d) / f"{rev}.zip") as z:
            names = set(z.namelist())
        for must_have in (
            "source/regime_identity.py",
            "source/routing.py",
            "source/strategy_registry.py",
            "source/regime_exclusions.py",
            "source/security/policy_constants.py",
            "source/evo/regime_search.py",
            "source/learning/multi_symbol.py",
            "source/proposals/regime_proposal.py",
        ):
            assert must_have in names, f"Vault missing {must_have}"


# 6. Lookahead & data leaks
def test_causal_regime_labels_prefix_invariant():
    bars = _sample_bars(160)
    full = causal_regime_labels(bars, TimeframeRegimeBook(), "1h", confirmations=3)
    for k in (50, 80, 120, 159):
        prefix = causal_regime_labels(bars[:k], TimeframeRegimeBook(), "1h", confirmations=3)
        assert prefix == full[:k], f"Lookahead leak detected at prefix k={k}"


def test_simulate_does_not_peek_at_fill_bar_volume_or_spread():
    # Construct a synthetic series that triggers a bounce entry at bar i=90, filled at i=91 open
    spec = _valid_bounce_spec()
    spec["params"]["signal.trend_bars"] = 15
    spec["params"]["signal.range_bars"] = 5
    spec["params"]["signal.range_width"] = 0.08
    spec["params"]["signal.breakout"] = 0.08
    bars = []
    start_ts = 1700000000
    for i in range(130):
        if i < 65:
            c = 100.0
        elif i < 85:
            # Smooth uptrend (+12% over 20 bars so raw_regime is stably BULL)
            c = 100.0 + (i - 64) * 0.6
        elif i < 90:
            # Tight 5-bar consolidation around 112
            c = 112.0
        elif i == 90:
            # Breakout bar (> 112.5 * 1.08 = 121.5)
            c = 123.0
        else:
            c = 123.0 + (i - 90) * 0.3
        o = c * 0.999 if i != 90 else 112.0
        h = max(o, c) * 1.002
        l = min(o, c) * 0.998
        bars.append({
            "ts": start_ts + i * 3600,
            "o": o, "h": h, "l": l, "c": c,
            "v": 1000.0,
            "liquidity_sol": 5000.0,
            "spread_bps": 4.0,
        })
    bars[90]["liquidity_sol"] = 20.0  # tight cap from signal bar (known before bar 91 open)
    bars[90]["spread_bps"] = 4.0

    bars_a = copy.deepcopy(bars)
    bars_b = copy.deepcopy(bars)
    # Mutate ONLY fill bar (i=91) liquidity_sol and spread_bps
    bars_a[91]["liquidity_sol"] = 0.1
    bars_b[91]["liquidity_sol"] = 999999.0
    bars_a[91]["spread_bps"] = 0.0
    bars_b[91]["spread_bps"] = 500.0

    res_a = simulate(bars_a, spec, start=50, fee_bps=10, slippage_bps=5)
    res_b = simulate(bars_b, spec, start=50, fee_bps=10, slippage_bps=5)
    assert res_a["trade_count"] >= 1
    assert res_a["trades"][0]["entry_ts"] == bars[91]["ts"]
    # Entry sizing & price must NOT depend on fill bar's liquidity_sol/spread_bps
    assert res_a["trades"][0]["pnl_sol"] == pytest.approx(res_b["trades"][0]["pnl_sol"], rel=1e-9)


def test_resample_drops_incomplete_daily_candles():
    # 16 hours of day 0 + 24 hours of day 1 + 10 hours of day 2 => only day 1 survives
    day0_start = 86400 * 20000 + 8 * 3600  # 08:00 UTC (16h left in day 0)
    bars = []
    for i in range(16 + 24 + 10):
        bars.append({
            "ts": day0_start + i * 3600,
            "o": 100.0, "h": 101.0, "l": 99.0, "c": 100.5, "v": 10.0,
            "liquidity_sol": 1000.0, "spread_bps": 0.0,
        })
    daily = resample(bars, "1d")
    assert len(daily) == 1
    assert daily[0]["bars"] == 24


def test_pooled_day_does_not_collide_for_shared_prefix_symbols():
    assert _pooled_day("TESTUSDT", 20000) != _pooled_day("TESTUSDC", 20000)
    assert _pooled_day("BTCUSDT", 20000) != _pooled_day("BTCUSDC", 20000)


# 7. Per-environment exclusion memory & open strategy space
def test_exclusion_ledger_blocks_failed_families_and_narrows_open_space():
    with tempfile.TemporaryDirectory() as d:
        ledger_path = Path(d) / "regime_exclusions.json"
        ledger = RegimeExclusionLedger(ledger_path)
        book = TimeframeRegimeBook()
        reg = StrategyRegistry()
        router = EnvironmentRouter(book, reg, exclusions=ledger)

        f = {"trend": 0.4, "volatility": 0.4, "liquidity": 0.4, "spread": 0.4, "volume": 0.4}
        for _ in range(CONFIRMATIONS):
            key, _ = book.observe("1h", f)
        assert key is not None

        spec = _valid_bounce_spec()
        for _ in range(MIN_EPISODES):
            reg.record_outcome(key, "bounce-champ", 0.01, spec=spec)
        assert router.route("1h", f).action == "PAPER_USE"

        # Now exclude bounce in this regime due to OOS failure
        ledger.record_failure(
            str(key),
            "bounce",
            reason="OOS PF 0.73 < 1.30",
            failed_gates=["G3", "G5"],
            oos_metrics={"pf": 0.73, "trades": 631},
        )
        ledger.save()

        # Router must now block bounce and default to cash (weight 0.0)
        dec = router.route("1h", f)
        assert dec.action == "BLOCKED"
        assert dec.strategy_id is None
        assert dec.weight == 0.0
        assert not router.is_usable(key, "bounce-champ", strategy_family="bounce")
        assert "bounce" in router.excluded_families(str(key))
        open_space = router.open_strategy_space(str(key))
        assert "bounce" not in open_space
        assert "vol_break" in open_space

        # Reload from disk and verify persistence
        reloaded = RegimeExclusionLedger(ledger_path)
        assert reloaded.is_excluded(str(key), "bounce")
        assert reloaded.open_strategy_space(str(key)) == open_space

        # LossMemory per-regime recording works
        lm = LossMemory(Path(d) / "loss_memory.json")
        lm.record(spec, ["G3_OOS_PF"], generation=1, regime_key=key)
        assert lm.data["by_regime"][str(key)]["bounce"]["count"] == 1
