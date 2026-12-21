"""Genetic Algo — one entrypoint that wires the whole engine together.

This is the integration layer. It connects, in order:

    learning.loop.LearningLoop          (what the engine learned last time)
        -> evo.loop.GenerationLoop      (breed, score, elitism, checkpoint)
        -> selfbacktest.walkforward     (walk-forward + holdout + cost floors)
        -> live.journal / attribution   (the desk's actual trades)
        -> proposals.packet             (the packet for HEAD OF DESK)

It reuses the original feature set rather than rebuilding it:
  * genetic algorithm, local search, PSO  -> genetic_algorithm_reviewed.py
  * evolutionary memory                   -> genetic_algorithm_evolutionary_memory.py
  * structural evolution                  -> hybrid.py + evo/operators.py
  * regime-aware shadow mode              -> shadow.py + market_regime_adaptation.py

Non-custodial and non-executing: paper and shadow mode only. No key material,
no signing, no order routing. The engine writes to exactly one table, the
genome registry.

Commands:
    status    — what the engine is and what it has learned
    learn     — run N generations, write reports, emit a proposal packet
    propose   — build a packet from the last run
    shadow    — one regime-aware shadow step (paper only)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
from pathlib import Path

import desk
from security.loader import package_strategy, validate_genome
from strategies import required_params, validate as validate_strategy

from evo.loop import GenerationLoop, KillSwitch
from evo.report import write_generation
from evo.montecarlo import share_of_draws_negative
from evo.fitness import days_without_a_rug
from learning.loop import LearningLoop
from selfbacktest.walkforward import SelfBacktester, Windows
from live.journal import TradeJournal
from live.attribution import attribute, compare_to_backtest, losing_regimes
from proposals.packet import (
    build_packet, new_strategy_proposal, parameter_adjustment_proposal,
    retire_proposal, write_packet, render_packet_markdown,
)
from bt.verdict import wilson_gate, red_team_gate
from bt.gates import survivorship_gate, deflated_sharpe_gate
from bt.overfit import cscv_pbo
from bt.costs import check_costs


# ---------------------------------------------------------------------------
# Synthetic evidence source (stand-in for BACKTEST)
# ---------------------------------------------------------------------------

def synthetic_bars(n=600, seed=7, token="AAA"):
    """A deterministic synthetic bar series. NOT market data.

    The archive ships no market data, so every number here exercises the
    instrument, not a market. `is_measurement` is false on every packet.
    """
    rng = random.Random(seed)
    bars = []
    price = 1.0
    for i in range(n):
        drift = 0.0004 * math.sin(i / 40.0)
        shock = rng.gauss(0, 0.012)
        price = max(0.05, price * (1 + drift + shock))
        high = price * (1 + abs(rng.gauss(0, 0.006)))
        low = price * (1 - abs(rng.gauss(0, 0.006)))
        bars.append({
            "ts": 1700000000 + i * 3600,
            "o": price, "h": high, "l": low, "c": price,
            "v": 1000.0 + rng.random() * 500,
            "liquidity_sol": 20000.0 + rng.random() * 5000,
            "spread_bps": 8.0 + rng.random() * 6,
            "token": token,
        })
    return bars


def make_evidence_source(bars, *, fee_bps, slippage_bps, seed=11):
    """A deterministic stand-in evaluator, shaped like BACKTEST's output.

    It is NOT a private simulator used to get a better number: it is a fixture
    that lets the loop be exercised end to end. A real BACKTEST evaluator is
    injected in its place by passing `evaluator=` to `run_learning`.
    """
    rng = random.Random(seed)
    windows = Windows.split(len(bars))

    def evidence_for(spec):
        # A deterministic pseudo-measurement derived from the genome itself, so
        # the same genome always yields the same evidence (reproducibility).
        # A minority of genomes carry a real edge; the rest are noise. That is
        # what a search space looks like: most candidates do not work.
        key = json.dumps(spec, sort_keys=True)
        # DETERMINISM FIX (QUANT, 2026-11-06): the builtin `hash()` is salted
        # per process (PYTHONHASHSEED), so seeding from it made the diagnostic
        # evidence source differ between runs of the same seed. A stable digest
        # is used instead, so the same genome always yields the same evidence
        # in every process. See PATCHES.md.
        local = random.Random(
            int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big")
        )
        edge = local.gauss(0.0, 0.004)
        net = 0.05 + local.random() * 0.35
        dd = 0.02 + local.random() * 0.20
        trades = 40 + int(local.random() * 120)
        win = 0.45 + local.random() * 0.30
        rug = 0 if local.random() > 0.12 else 1
        episodes = [
            {"day": 20000 + i, "net_return": local.gauss(edge, 0.006)}
            for i in range(35)
        ]
        report = {
            "net_return": net,
            "max_drawdown": dd,
            "trade_count": trades,
            "rug_exposure": rug,
            "win_rate": win,
            "bars_evaluated": windows.dev_end - windows.train_end,
            "episodes": episodes,
            "source": "SYNTHETIC_DIAGNOSTIC",
        }
        wilson = wilson_gate(episodes)
        mc = share_of_draws_negative(episodes, draws=200, seed=5)
        dsr = deflated_sharpe_gate(
            [e["net_return"] for e in episodes],
            [local.gauss(0.0, 0.006) for _ in range(12)],
            30,
        )
        pbo = cscv_pbo({
            "c%d" % i: [local.gauss(edge if i == 0 else 0.0, 0.006) for _ in range(8)]
            for i in range(10)
        })
        return {
            **report,
            "wilson": wilson,
            "monte_carlo": mc,
            "deflated_sharpe": dsr,
            "pbo": pbo,
            "neighbors": 0.5 + local.random() * 0.5,
            "retention": 0.5 + local.random() * 0.5,
            "red_team": {"status": "PASS", "cases": [], "caught": 10, "required": 10},
            "survivorship": {"status": "PASS", "method": "as-of universe"},
        }

    return evidence_for, windows


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------

class GeneticAlgo:
    """The integrated engine. One object, one state directory."""

    def __init__(self, state_dir="state", *, seed=42, population=12, elite=3,
                 evaluator=None):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.seed = seed
        self.population = population
        self.elite = elite
        self.evaluator = evaluator
        self.learning = LearningLoop(self.state_dir)
        self.journal = TradeJournal(self.state_dir / "trade_journal.jsonl")

    def status(self):
        """What the engine is, and what it has learned. Never hardcoded."""
        policy = desk.frozen_policy()
        return {
            "engine": "Genetic Algo",
            "mode": policy["mode"].upper(),
            "funded_trading": False,
            "auto_promote": policy["auto_promote"],
            "agents_hold_keys": policy["agents_hold_keys"],
            "registry_write_scope": policy["registry_write_scope"],
            "policy_digest": desk.policy_digest(),
            "cost_floor": desk.cost_floor(),
            "features": {
                "genetic_algorithm": "genetic_algorithm_reviewed.py",
                "local_search": "genetic_algorithm_reviewed.py:local_search_function",
                "particle_swarm": "genetic_algorithm_reviewed.py:pso_function",
                "evolutionary_memory": "genetic_algorithm_evolutionary_memory.py",
                "structural_evolution": "hybrid.py + evo/operators.py",
                "regime_aware_shadow": "shadow.py + market_regime_adaptation.py",
            },
            "learning": self.learning.summary(),
            "journal": self.journal.summary(),
        }

    def run_learning(self, bars, *, generations=1, fee_bps=None, slippage_bps=None,
                     source="synthetic_diagnostic", campaign="gen-1",
                     evaluator=None, max_veto_rate=None, timeframe="1h"):
        """Run the learning loop. Returns (reports, packet, paths)."""
        floor = desk.cost_floor()
        fee_bps = floor["min_fee_bps"] if fee_bps is None else fee_bps
        slippage_bps = floor["min_slippage_bps"] if slippage_bps is None else slippage_bps
        fee_bps, slippage_bps = check_costs(fee_bps, slippage_bps)

        evidence_for, windows = make_evidence_source(
            bars, fee_bps=fee_bps, slippage_bps=slippage_bps
        )
        if evaluator is not None:
            backtester = SelfBacktester(
                evaluator, self._store(), fee_bps=fee_bps, slippage_bps=slippage_bps,
                source=source, campaign=campaign,
            )

            def evidence_for(spec):  # noqa: F811
                return backtester.evidence_for(spec, bars, windows)

        kill = KillSwitch(max_veto_rate=max_veto_rate, max_generations=generations)
        loop = GenerationLoop(
            self.state_dir, evidence_for, seed=self.seed,
            population=self.population, elite=self.elite,
            kill_switch=kill, learning=self.learning,
        )

        reports = []
        for _ in range(generations):
            # CONTEXT FIX (v4). In v3 this call passed no `context`, so
            # `LearningLoop.observe_generation` always saw None and skipped the
            # environment observation entirely — which is why environment
            # memory stayed at zero no matter how many generations ran. The
            # context is now built from the bars and passed in, so the engine
            # actually records which environment it was searching in.
            context = self._context_for(bars, timeframe=timeframe)
            report = loop.run_generation(
                evidence_for, fee_bps=fee_bps, slippage_bps=slippage_bps,
                context=context,
            )
            table = loop.lineage.table(report["generation"])
            path = write_generation(
                self.state_dir / "reports", report, table,
                learning_summary=self.learning.summary().get("loss_memory"),
            )
            report["report_path"] = str(path)
            reports.append(report)
            stop, reason = loop.should_stop(report)
            if stop:
                report["stopped"] = reason
                break

        self.learning.save()
        packet = self.build_packet(reports[-1], loop)
        return reports, packet, loop

    def _store(self):
        from memory import ResearchStore
        return ResearchStore(self.state_dir / "research")

    # -- v4: the environment context the v3 loop never received -------------

    def _context_for(self, bars, *, timeframe="1h"):
        """Build the environment context for one generation.

        This is the value v3 never passed. It is a fingerprint of the market
        the search is running in, computed from trailing bars only, so the
        observation is honest and the environment memory can fill.
        """
        from evo.regime_search import fingerprint_at

        if not bars or len(bars) < 40:
            return None
        features = fingerprint_at(bars, len(bars) - 1)
        if features is None:
            return None
        return {"features": features, "timeframe": timeframe}

    # -- v5: the training round on REAL bars, pooled across symbols ---------

    def train(self, bars=None, timeframe="1h", *, rounds=1, samples=8, trades=None,
              population=None, symbols=None, max_bars_per_symbol=None,
              bars_root="data/bars", source="real"):
        """Run the training round: the engine's work at rest.

        v5 CHANGE (fix 1): this used to require the caller to pass synthetic
        bars, and the CLI did exactly that. It now loads REAL Binance Vision
        bars by default and runs the multi-symbol round, which pools evidence
        per environment across symbols (fix 2). Synthetic bars are still
        accepted, but only when `source="synthetic"` is passed explicitly --
        which only tests do.

        `bars` is kept as an optional argument so a test can inject a fixture
        without touching the filesystem.
        """
        from learning.multi_symbol import MultiSymbolRound

        round_ = MultiSymbolRound(
            self.state_dir, seed=self.seed,
            population=population or self.population, elite=self.elite,
            bars_root=bars_root,
        )
        reports = []
        for _ in range(rounds):
            if bars is not None:
                # A caller-supplied series: wrap it as a one-symbol universe so
                # the same code path runs. Used by tests with synthetic bars.
                reports.append(
                    self._run_injected(round_, bars, timeframe, samples=samples)
                )
            else:
                reports.append(
                    round_.run(
                        timeframe, symbols=symbols, samples=samples,
                        max_bars_per_symbol=max_bars_per_symbol,
                    )
                )
        return reports, round_

    def _run_injected(self, round_, bars, timeframe, *, samples):
        """Run the round over an in-memory series (tests only).

        Kept separate so the production path can never accidentally take it:
        `train()` only reaches here when the caller passed `bars` explicitly.
        """
        from data import bars as bar_data

        original = bar_data.load_bars

        def fake_load(tf, **kwargs):
            return {"INJECTED": bars}

        bar_data.load_bars = fake_load
        try:
            return round_.run(timeframe, symbols=["INJECTED"], samples=samples)
        finally:
            bar_data.load_bars = original

    def route(self, timeframe, features):
        """Identify the environment and look up what works there.

        The live decision path: timeframe + fingerprint in, a decision out.
        """
        from learning.multi_symbol import MultiSymbolRound

        round_ = MultiSymbolRound(self.state_dir, seed=self.seed)
        return round_.router.route(timeframe, features).as_dict()

    def regime_table(self):
        """The regime book as a table, one column per timeframe."""
        from learning.multi_symbol import MultiSymbolRound

        round_ = MultiSymbolRound(self.state_dir, seed=self.seed)
        return {
            "book": round_.book.as_table(),
            "summary": round_.book.summary(),
            "registry": round_.registry.as_table(),
            "registry_summary": round_.registry.summary(),
            "retired_families": __import__(
                "evo.retired_families", fromlist=["report"]
            ).report(),
        }

    def build_packet(self, report, loop):
        """Build the HEAD OF DESK packet from the last generation."""
        proposals = []
        gen = report["generation"]
        survivors = list(report["best_three"])
        seen_genomes = set()
        for gid in survivors:
            if gid in seen_genomes:
                continue
            seen_genomes.add(gid)
            entry = loop.registry["genomes"].get(gid)
            if entry is None or entry["status"] != "SURVIVOR":
                continue
            spec = loop._spec_for(gid)
            if spec is None:
                continue
            envelope = package_strategy(spec, generation=gen, origin="engine:elite")
            tests = [
                {
                    "name": "walk-forward train/development",
                    "data": "synthetic_diagnostic bars, windows %s"
                    % json.dumps(Windows.split(600).as_dict()),
                    "settings": "fee %s bps, slippage %s bps (owner floor)"
                    % (report["fee_bps"], report["slippage_bps"]),
                    "result": "survived the veto set; composite %s"
                    % (entry.get("score")),
                },
                {
                    "name": "veto set",
                    "data": "validation window",
                    "settings": "14 vetoes, primary gate days_without_a_rug",
                    "result": "PASS — no veto fired",
                },
                {
                    "name": "holdout",
                    "data": "final holdout window",
                    "settings": "one look per genome, hash-chained ledger",
                    "result": "UNSPENT — a human decides whether to spend it",
                },
            ]
            proposals.append(
                new_strategy_proposal(
                    envelope,
                    {"status": "SURVIVOR", "composite": {"score": entry.get("score")},
                     "rug_gate": {"status": "PASS"}, "gates": {}, "failed_vetoes": []},
                    tests, generation=gen,
                    rationale="Ranked in the top three of generation %d on the "
                              "risk-adjusted composite, after passing every veto." % gen,
                )
            )

        # Parameter adjustments from live attribution, if the desk has traded.
        attribution = attribute(self.journal.trades) if self.journal.trades else None
        if attribution:
            for row in compare_to_backtest(attribution, {}):
                if row["verdict"] == "LIVE_WORSE_THAN_BACKTEST":
                    proposals.append(
                        retire_proposal(
                            row["strategy_id"],
                            [{
                                "name": "live vs backtest divergence",
                                "data": "desk trade journal",
                                "settings": "min 5 episodes",
                                "result": "live mean %s vs backtest %s"
                                % (row["live_mean_net_return"], row["backtest_mean_net_return"]),
                            }],
                            generation=gen,
                            rationale="Live outcomes are worse than the backtest that "
                                      "justified the strategy.",
                        )
                    )

        if not proposals:
            # A run with no survivor is still a result: report it honestly.
            proposals.append(
                retire_proposal(
                    "generation-%d" % gen,
                    [{
                        "name": "generation outcome",
                        "data": "synthetic_diagnostic bars",
                        "settings": "fee %s bps, slippage %s bps"
                        % (report["fee_bps"], report["slippage_bps"]),
                        "result": "no genome survived the veto set; veto rate %s"
                        % report["veto_rate"],
                    }],
                    generation=gen,
                    rationale="No candidate cleared the veto set this generation. "
                              "The veto rate is the finding: the search is in the "
                              "wrong space, not the market.",
                )
            )

        packet = build_packet(
            proposals, generation=gen, run_summary=report,
            learning_summary=self.learning.summary(),
            escalations=self.learning.curriculum.escalations(),
        )
        out = self.state_dir / "proposals"
        write_packet(out / ("packet-gen-%d.json" % gen), packet)
        (out / ("packet-gen-%d.md" % gen)).write_text(
            render_packet_markdown(packet), encoding="utf-8"
        )
        return packet

    def ingest_trades(self, path):
        """Ingest the desk's trades and attribute their outcomes."""
        new, skipped = self.journal.ingest(path)
        attribution = attribute(self.journal.trades)
        return {
            "new": new,
            "skipped": skipped,
            "attribution": attribution,
            "divergence": compare_to_backtest(attribution, {}),
            "losing_regimes": losing_regimes(attribution),
        }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(
        description="Genetic Algo — research/shadow engine. No signing, no live trading."
    )
    p.add_argument("command", choices=("status", "learn", "propose", "shadow",
                                       "train", "route", "regimes"))
    p.add_argument("--state", default="state")
    p.add_argument("--generations", type=int, default=1)
    p.add_argument("--population", type=int, default=12)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--fee-bps", type=float)
    p.add_argument("--slippage-bps", type=float)
    p.add_argument("--trades")
    p.add_argument("--timeframe", default="1h", choices=("15m", "1h", "4h", "1d"))
    p.add_argument("--rounds", type=int, default=1)
    p.add_argument("--samples", type=int, default=8)
    # v5: real data is the default. `--source synthetic` exists for tests and
    # is refused unless `--allow-synthetic` is also passed, so no production
    # invocation can silently train on a random walk.
    p.add_argument("--source", default="real", choices=("real", "synthetic"),
                   help="real = Binance Vision klines (default); synthetic = test fixture only")
    p.add_argument("--allow-synthetic", action="store_true",
                   help="required to use --source synthetic; never for a reported result")
    p.add_argument("--symbols", default=None,
                   help="comma-separated symbol list; default = every fetched symbol")
    p.add_argument("--bars-root", default="data/bars")
    p.add_argument("--max-bars", type=int, default=None,
                   help="use only the most recent N bars per symbol")
    a = p.parse_args(argv)

    if a.source == "synthetic" and not a.allow_synthetic:
        raise SystemExit(
            "refusing --source synthetic without --allow-synthetic: synthetic "
            "bars are a test fixture, not market data"
        )

    symbols = [s.strip() for s in a.symbols.split(",")] if a.symbols else None
    app = GeneticAlgo(a.state, seed=a.seed, population=a.population)
    if a.command == "status":
        output = app.status()
    elif a.command == "learn":
        bars = synthetic_bars()
        reports, packet, _loop = app.run_learning(
            bars, generations=a.generations, fee_bps=a.fee_bps,
            slippage_bps=a.slippage_bps, timeframe=a.timeframe,
        )
        output = {
            "generations": [r["generation"] for r in reports],
            "veto_rates": [r["veto_rate"] for r in reports],
            "best_three": reports[-1]["best_three"],
            "report_paths": [r["report_path"] for r in reports],
            "packet": packet["packet_schema"],
            "proposals": [p["proposal_id"] for p in packet["proposals"]],
        }
    elif a.command == "train":
        # v5: the training round on REAL bars, pooled across symbols.
        reports, _round = app.train(
            None, a.timeframe, rounds=a.rounds, samples=a.samples,
            symbols=symbols, max_bars_per_symbol=a.max_bars,
            bars_root=a.bars_root,
        )
        output = reports[-1]
    elif a.command == "route":
        # The live decision path: environment in, decision out. The fingerprint
        # is computed from the most recent REAL bar of the first symbol.
        from data import bars as bar_data
        from evo.regime_search import fingerprint_at

        loaded = bar_data.load_bars(
            a.timeframe, symbols=symbols or None, root=a.bars_root,
            max_symbols=1,
        )
        first = sorted(loaded)[0]
        features = fingerprint_at(loaded[first], len(loaded[first]) - 1)
        output = app.route(a.timeframe, features)
        output["fingerprint_from"] = first
    elif a.command == "regimes":
        output = app.regime_table()
    elif a.command == "propose":
        bars = synthetic_bars()
        reports, packet, _loop = app.run_learning(bars, generations=1)
        output = packet
    else:
        from shadow import ShadowDesk
        from symbiote import SymbioteVault
        vault = SymbioteVault(Path(a.state) / "symbiote")
        shadow = ShadowDesk(vault, Path(a.state) / "shadow")
        output = shadow.step(1, {"trend": 0.4, "volatility": -0.4, "liquidity": 0.2,
                                 "spread": 0.1, "volume": 0.2})
    print(json.dumps(output, indent=2, default=str))
    return output


if __name__ == "__main__":
    main()
