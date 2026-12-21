"""The generation loop: generations, elitism, checkpoints, kill switch.

The loop is an offline process. It writes to exactly one place — the genome
registry — and it can never change a risk limit, sign a transaction, move
funds, or promote itself.

Determinism: the loop takes an explicit seed and never touches global RNG
state. Same seed, same parents, same operators produce byte-identical offspring.

The kill switch: `KillSwitch` stops the loop between generations when a
condition is met (a veto rate above a ceiling, a wall-clock budget, or an
explicit operator request). It is checked at the top of every generation, so a
run can always be stopped without losing the checkpoint.
"""
from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path

from evo import operators
from evo.fitness import score_genome, veto_rate, rank_survivors
from evo.lineage import Lineage, record_child, _encode_state
from evo.validate import validate
from security.loader import package_strategy, GenomeRejected


class KillSwitch:
    """Stops the loop between generations. Never mid-generation."""

    def __init__(self, max_veto_rate=None, max_seconds=None, max_generations=None):
        self.max_veto_rate = max_veto_rate
        self.max_seconds = max_seconds
        self.max_generations = max_generations
        self._start = time.time()
        self._requested = False
        self.reason = None

    def request(self, reason="operator requested stop"):
        self._requested = True
        self.reason = reason

    def check(self, generation, veto_rate_value):
        if self._requested:
            return True, self.reason
        if self.max_generations is not None and generation >= self.max_generations:
            return True, "generation cap reached"
        if self.max_seconds is not None and time.time() - self._start > self.max_seconds:
            return True, "time budget exhausted"
        if self.max_veto_rate is not None and veto_rate_value > self.max_veto_rate:
            return True, (
                "veto rate %.4f above ceiling %.4f: searching in the wrong space"
                % (veto_rate_value, self.max_veto_rate)
            )
        return False, None


class GenerationLoop:
    """One run of the evolution loop over a population of genomes."""

    def __init__(self, state_dir, evaluator, *, seed=42, population=12, elite=3,
                 mutation_rate=0.25, structural_rate=0.10, kill_switch=None,
                 learning=None, regime_book=None, router=None):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.registry_path = self.state_dir / "genome_registry.json"
        self.lineage = Lineage(self.state_dir / "lineage.jsonl")
        self.evaluator = evaluator
        self.seed = int(seed)
        self.population_size = int(population)
        self.elite = int(elite)
        self.mutation_rate = mutation_rate
        self.structural_rate = structural_rate
        self.kill_switch = kill_switch or KillSwitch()
        self.learning = learning
        # REGIME-AWARE SEARCH (v4). When a regime book is supplied the loop
        # gains a second, per-environment objective. When it is not, the v3
        # single-objective path runs unchanged, so nothing that worked before
        # stops working. See `run_regime_generation`.
        self.regime_book = regime_book
        self.router = router
        self.rng = random.Random(self.seed)
        self.registry = self._load_registry()
        self.generation = self._next_generation()

    # -- registry: the engine's ONLY write target ---------------------------

    def _load_registry(self):
        if self.registry_path.exists():
            return json.loads(self.registry_path.read_text(encoding="utf-8"))
        return {"schema": "genome_registry/1", "generations": [], "genomes": {}}

    def _save_registry(self):
        temp = self.registry_path.with_name(self.registry_path.name + ".tmp")
        with temp.open("w", encoding="utf-8") as out:
            json.dump(self.registry, out, indent=2, sort_keys=True, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, self.registry_path)

    def _next_generation(self):
        gens = self.registry.get("generations", [])
        return (max((g["generation"] for g in gens), default=0) + 1) if gens else 1

    def _register(self, envelope, status, score, failed_vetoes, origin):
        self.registry["genomes"][envelope["genome_id"]] = {
            "genome_id": envelope["genome_id"],
            "genome_hash": envelope["genome_hash"],
            "generation": envelope["generation"],
            "origin": origin,
            "status": status,
            "score": score,
            "failed_vetoes": list(failed_vetoes or []),
        }

    # -- one generation -----------------------------------------------------

    def run_generation(self, evidence_for, *, fee_bps, slippage_bps, context=None):
        """Run one generation. Returns the generation report dict.

        `evidence_for(spec)` returns the validation-window evidence for a
        genome. The loop never scores a backtest itself: BACKTEST owns the
        simulator, and this loop consumes its output.
        """
        gen = self.generation
        started = time.time()

        # 1. Build the population: elites from the previous generation, then
        #    offspring from mutation, crossover, local search and PSO.
        population = self._build_population(gen)

        # 2. Score every genome. Vetoes first, then the composite.
        results = []
        for spec, envelope, record in population:
            evidence = evidence_for(spec)
            scored = score_genome(
                spec,
                evidence,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                red_team=evidence.get("red_team"),
                survivorship=evidence.get("survivorship"),
                pbo=evidence.get("pbo"),
                neighbors=evidence.get("neighbors"),
                dsr=evidence.get("deflated_sharpe"),
                monte_carlo=evidence.get("monte_carlo"),
                retention=evidence.get("retention"),
            )
            scored["genome_id"] = envelope["genome_id"]
            scored["spec"] = spec
            results.append(scored)

            self._register(
                envelope,
                scored["status"],
                (scored.get("composite") or {}).get("score"),
                scored["failed_vetoes"],
                envelope["origin"],
            )
            self.lineage.append(
                record_child(
                    envelope["genome_id"], gen, record["parents"],
                    record["operators"], record.get("seed", self.seed), scored["status"],
                    score=(scored.get("composite") or {}).get("score"),
                    failed_vetoes=scored["failed_vetoes"],
                    repairs=record.get("repairs"),
                    origin=envelope["origin"],
                    rng_state=record.get("rng_state"),
                )
            )

        rate = veto_rate(results)
        survivors = rank_survivors(results)
        # Best three DISTINCT genomes. A single survivor must not fill all three
        # slots: that would overstate how much the generation actually found.
        best = []
        seen = set()
        for r in survivors:
            if r["genome_id"] in seen:
                continue
            seen.add(r["genome_id"])
            best.append(r)
            if len(best) == 3:
                break

        # 3. Feed the generation's failures into the learning memory.
        if self.learning is not None:
            self.learning.observe_generation(gen, results, context=context)

        report = {
            "generation": gen,
            "population_size": len(results),
            "survivors": len(survivors),
            "vetoed": len(results) - len(survivors),
            "veto_rate": rate,
            "best_three": [r["genome_id"] for r in best],
            "best_scores": [r["composite"]["score"] for r in best],
            "elite": self.elite,
            "seed": self.seed,
            "fee_bps": fee_bps,
            "slippage_bps": slippage_bps,
            "elapsed_seconds": round(time.time() - started, 3),
            "lineage_path": str(self.lineage.path),
            "registry_path": str(self.registry_path),
            "veto_reasons": _veto_reasons(results),
        }

        self.registry["generations"].append(
            {
                "generation": gen,
                "population_size": report["population_size"],
                "survivors": report["survivors"],
                "veto_rate": rate,
                "best_three": report["best_three"],
                "seed": self.seed,
            }
        )
        self._save_registry()

        # 4. Checkpoint the survivors so the next generation can warm-start.
        self._checkpoint(gen, survivors)
        self.generation = gen + 1
        return report

    def _build_population(self, gen):
        """Elites first, then offspring. Every genome is validated before scoring."""
        population = []
        previous = self._previous_survivors()
        previous_specs = [spec for _gid, spec in previous]

        # Elitism: carry the best genomes forward unchanged. The source genome is
        # recorded as the elite's parent, so the elite is reconstructable too.
        for gid, spec in previous[: self.elite]:
            envelope = package_strategy(spec, generation=gen, origin="engine:elite")
            validate(envelope)
            population.append(
                (spec, envelope, {"parents": [gid], "operators": [], "seed": self.seed,
                                  "repairs": []})
            )

        # Seed the first generation with random genomes.
        while len(population) < self.population_size:
            if not previous_specs:
                state = self.rng.getstate()
                spec = operators.random_genome(self.rng)
                record = {"parents": [], "operators": [], "seed": self.seed,
                          "repairs": [], "rng_state": _encode_state(state)}
                origin = "engine:seed"
            else:
                spec, record, origin = self._breed(previous_specs)
            envelope = package_strategy(spec, generation=gen, origin=origin)
            validate(envelope)
            population.append((spec, envelope, record))
        return population

    def _breed(self, previous):
        """Produce one offspring. Records parents, operators and the seed."""
        roll = self.rng.random()
        if roll < 0.10:
            state = self.rng.getstate()
            spec = operators.random_genome(self.rng)
            return spec, {"parents": [], "operators": [], "seed": self.seed,
                          "repairs": [], "rng_state": _encode_state(state)}, "engine:immigration"
        if roll < 0.35:
            parent = self.rng.choice(previous)
            state = self.rng.getstate()
            child, record = operators.mutate(
                parent, self.rng, rate=self.mutation_rate,
                structural_rate=self.structural_rate,
            )
            record["parents"] = [parent]
            record["rng_state"] = _encode_state(state)
            return child, record, "engine:mutation"
        if roll < 0.60:
            a, b = self.rng.choice(previous), self.rng.choice(previous)
            state = self.rng.getstate()
            child, record = operators.crossover(a, b, self.rng)
            record["parents"] = [a, b]
            record["rng_state"] = _encode_state(state)
            return child, record, "engine:crossover"
        if roll < 0.80:
            parent = self.rng.choice(previous)
            state = self.rng.getstate()
            neighbours = operators.local_search(parent, self.rng)
            if neighbours:
                child, record = neighbours[0]
                record["parents"] = [parent]
                record["rng_state"] = _encode_state(state)
                return child, record, "engine:local_search"
            child, record = operators.mutate(parent, self.rng)
            record["parents"] = [parent]
            record["rng_state"] = _encode_state(state)
            return child, record, "engine:mutation"
        # PSO: move a particle toward the population best.
        parent = self.rng.choice(previous)
        best = previous[0]
        state = self.rng.getstate()
        child, _velocity, record = operators.pso_step(
            parent, {}, parent, best, self.rng
        )
        record["parents"] = [parent, best]
        record["rng_state"] = _encode_state(state)
        return child, record, "engine:pso"

    def _previous_survivors(self):
        """The best genomes from the last generation, as gene blocks."""
        gens = self.registry.get("generations", [])
        if not gens:
            return []
        last = gens[-1]
        out = []
        for gid in last.get("best_three", []):
            entry = self.registry["genomes"].get(gid)
            if entry is None:
                continue
            spec = self._spec_for(gid)
            if spec is not None:
                out.append((gid, spec))
        return out

    def _spec_for(self, genome_id):
        """Recover a gene block from the checkpoint store."""
        path = self.state_dir / "checkpoints" / (genome_id + ".json")
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))["strategy"]

    def _checkpoint(self, gen, survivors):
        """Persist survivors so the next generation can warm-start from them."""
        ckpt = self.state_dir / "checkpoints"
        ckpt.mkdir(parents=True, exist_ok=True)
        for r in survivors:
            envelope = package_strategy(
                r["spec"], generation=gen, origin="engine:elite"
            )
            path = ckpt / (envelope["genome_id"] + ".json")
            with path.open("w", encoding="utf-8") as out:
                json.dump(envelope, out, indent=2, sort_keys=True, allow_nan=False)

    def should_stop(self, report):
        return self.kill_switch.check(report["generation"], report["veto_rate"])

    # -- REGIME-AWARE GENERATION (v4) --------------------------------------

    def run_regime_generation(self, evidence_by_regime, *, fee_bps, slippage_bps,
                              generation=None):
        """One generation with a PER-ENVIRONMENT objective.

        This is the v4 addition. It does not replace `run_generation`; it sits
        beside it and is used when a regime book is present. The difference is
        the objective:

            v3  score every genome once, rank globally, keep the top three
            v4  score every genome in every environment it was measured in,
                then select the best genome PER ENVIRONMENT

        The result is a portfolio of specialists, not a champion. Everything
        that protects the desk is unchanged: genomes still go through
        `package_strategy` -> `validate_genome` (the frozen wall), and
        `score_genome` is still the only scorer (the veto set).

        `evidence_by_regime(spec, key)` returns the evidence packet for that
        genome in that environment, or None when it was not measured there.
        """
        if self.regime_book is None:
            raise ValueError(
                "run_regime_generation needs a regime_book; construct the loop "
                "with regime_book=TimeframeRegimeBook(...)"
            )
        from evo.regime_search import RegimeAwareSearch

        gen = self.generation if generation is None else int(generation)
        started = time.time()

        search = RegimeAwareSearch(
            self.regime_book, seed=self.seed, population=self.population_size,
            elite=self.elite, mutation_rate=self.mutation_rate,
            structural_rate=self.structural_rate, router=self.router,
        )
        portfolio = search.run(
            evidence_by_regime, generation=gen,
            fee_bps=fee_bps, slippage_bps=slippage_bps,
        )

        # Register every specialist in the genome registry, which is the
        # engine's only write target. The registry now records WHICH
        # environment a genome won, not just that it won.
        for text, specialist in portfolio.specialists.items():
            envelope = package_strategy(
                specialist.spec, generation=gen, origin="engine:specialist"
            )
            validate(envelope)
            self.registry["genomes"][envelope["genome_id"]] = {
                "genome_id": envelope["genome_id"],
                "genome_hash": envelope["genome_hash"],
                "generation": gen,
                "origin": "engine:specialist",
                "status": "SPECIALIST",
                "score": specialist.score,
                "failed_vetoes": [],
                "regime": text,
                "timeframe": specialist.key.timeframe,
            }
            self.lineage.append(
                record_child(
                    envelope["genome_id"], gen, [specialist.genome_id],
                    [{"op": "regime_selection", "regime": text}],
                    self.seed, "SPECIALIST", score=specialist.score,
                    failed_vetoes=[], repairs=[], origin="engine:specialist",
                )
            )

        report = {
            "generation": gen,
            "objective": "portfolio_of_specialists",
            "population_size": portfolio.population_size,
            "environments": len(portfolio.specialists) + len(portfolio.empty_environments),
            "specialists": len(portfolio.specialists),
            "empty_environments": list(portfolio.empty_environments),
            "veto_rate": portfolio.veto_rate,
            "best_three": [
                s.genome_id for _k, s in sorted(portfolio.specialists.items())[:3]
            ],
            "best_scores": [
                s.score for _k, s in sorted(portfolio.specialists.items())[:3]
            ],
            "elite": self.elite,
            "seed": self.seed,
            "fee_bps": fee_bps,
            "slippage_bps": slippage_bps,
            "elapsed_seconds": round(time.time() - started, 3),
            "lineage_path": str(self.lineage.path),
            "registry_path": str(self.registry_path),
            "veto_reasons": _veto_reasons_from_records(portfolio.records),
            "portfolio": portfolio.as_dict(),
        }

        self.registry["generations"].append(
            {
                "generation": gen,
                "objective": "portfolio_of_specialists",
                "population_size": report["population_size"],
                "specialists": report["specialists"],
                "veto_rate": portfolio.veto_rate,
                "best_three": report["best_three"],
                "seed": self.seed,
            }
        )
        self._save_registry()
        self.generation = gen + 1
        return report


def _veto_reasons(results):
    """Count how often each veto fired. A high count is a search-space signal."""
    counts = {}
    for r in results:
        for name in r.get("failed_vetoes", []):
            counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def _veto_reasons_from_records(records):
    """The same count, over regime records instead of flat results.

    Kept separate rather than overloading `_veto_reasons`, because a regime
    record is a different shape and silently accepting both would hide a bug.
    """
    counts = {}
    for rec in records:
        for name in rec.failed_vetoes:
            counts[name] = counts.get(name, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))
