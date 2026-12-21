"""Versioned, repeatable optimization on top of genetic_algorithm_reviewed.py.

Keeps the source optimizer intact while producing a distinct upgraded optimizer
that warm-starts from discovered candidates and favors productive search areas.

Requires: genetic_algorithm_reviewed.py (same directory), numpy.
Run: python genetic_algorithm_evolutionary_memory.py
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
from math import ceil
from typing import Any

import numpy as np

from genetic_algorithm_reviewed import (
    AlgorithmSpec,
    GeneticAlgorithm,
    Hyperparameter,
    MachineLearningAlgorithm,
    Problem,
    distance,
    evaluate_gradient_descent,
    evaluate_momentum,
    evaluate_ridge,
)


def candidate_signature(candidate: MachineLearningAlgorithm) -> tuple[Any, ...]:
    """Stable identity for the scalar/choice hyperparameters this framework supports."""
    return (candidate.algorithm, tuple(sorted(candidate.hyperparameters.items())))


class RecordingProblem(Problem):
    """Record improvements even when they occur inside local search or PSO.

    The all-time record is scoped to ONE fixed evaluation context. When the
    dataset/noise regime changes, create a fresh RecordingProblem and re-score
    any transferred candidates on that new context.
    """

    def __init__(
        self,
        algorithms: list[AlgorithmSpec],
        context: Any,
        target_fitness: float = 0.0,
        archive_per_algorithm: int = 16,
        cache_evaluations: bool = True,
    ) -> None:
        super().__init__(algorithms, context, cache_evaluations)
        if archive_per_algorithm < 1:
            raise ValueError("archive_per_algorithm must be >= 1")
        self.target_fitness = target_fitness
        self.archive_per_algorithm = archive_per_algorithm
        self.improvement_history: list[MachineLearningAlgorithm] = []
        self._best_distance = float("inf")
        self._top_candidates: dict[str, dict[tuple[Any, ...], MachineLearningAlgorithm]] = {}
        self.unique_evaluations = 0
        self._observed: set[tuple[Any, ...]] = set()

    def fitness_function(self, candidate: MachineLearningAlgorithm) -> float:
        fitness = super().fitness_function(candidate)
        key = candidate_signature(candidate)
        if key not in self._observed:
            self._observed.add(key)
            self.unique_evaluations += 1
        score = distance(fitness, self.target_fitness)
        if score < self._best_distance - 1e-12:
            self._best_distance = score
            self.improvement_history.append(candidate.copy())

        bucket = self._top_candidates.setdefault(candidate.algorithm, {})
        if key not in bucket:
            bucket[key] = candidate.copy()
            if len(bucket) > self.archive_per_algorithm:
                worst_key = max(
                    bucket,
                    key=lambda k: distance(bucket[k].fitness, self.target_fitness),
                )
                del bucket[worst_key]
        return fitness

    def archive(self) -> list[MachineLearningAlgorithm]:
        results = [c.copy() for group in self._top_candidates.values() for c in group.values()]
        results.sort(key=lambda c: distance(c.fitness, self.target_fitness))
        return results


@dataclass(frozen=True)
class RunDiagnostics:
    """Observable signs of stalled search and domain-boundary pressure."""
    stalled: bool
    generations_completed: int
    final_target_distance: float
    boundary_parameters: tuple[str, ...]


class EvolvingGeneticAlgorithm(GeneticAlgorithm):
    """Adds cross-run transfer, versioning and focused (nonexclusive) search.

    Search windows are sampling preferences; AlgorithmSpec boundaries remain
    the hard legal limits. Full-range exploration is always retained.
    """

    def __init__(
        self,
        algorithms: list[AlgorithmSpec],
        *,
        version: int = 1,
        warm_start: list[MachineLearningAlgorithm] | None = None,
        search_windows: dict[str, dict[str, tuple[float, float]]] | None = None,
        full_range_probability: float = 0.25,
        prior_improvements: list[MachineLearningAlgorithm] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(algorithms, **kwargs)
        if version < 1:
            raise ValueError("version must be positive")
        if not 0.0 <= full_range_probability <= 1.0:
            raise ValueError("full_range_probability must be in [0, 1]")
        self.version = version
        self.warm_start = [c.copy() for c in (warm_start or [])]
        self.prior_improvements = [c.copy() for c in (prior_improvements or [])]
        self.full_range_probability = full_range_probability
        self.search_windows: dict[str, dict[str, tuple[float, float]]] = {}
        for algorithm_name, settings in (search_windows or {}).items():
            if algorithm_name not in self.algorithms:
                raise ValueError(f"Unknown algorithm: {algorithm_name}")
            numeric = {
                p.name: p for p in self.algorithms[algorithm_name].hyperparameters
                if p.kind in ("float", "int")
            }
            for param_name, (lo, hi) in settings.items():
                if param_name not in numeric:
                    raise ValueError(f"Not a numeric hyperparameter: {param_name}")
                domain = numeric[param_name]
                if not (domain.low <= lo < hi <= domain.high):
                    raise ValueError(f"Window outside safe domain: {algorithm_name}.{param_name}")
                self.search_windows.setdefault(algorithm_name, {})[param_name] = (lo, hi)

    def randomly_generate_algorithm(self) -> MachineLearningAlgorithm:
        spec = self.rng.choice(list(self.algorithms.values()))
        values: dict[str, Any] = {}
        for param in spec.hyperparameters:
            window = self.search_windows.get(spec.name, {}).get(param.name)
            if window and self.rng.random() >= self.full_range_probability:
                low, high = window
                value = (
                    self.rng.randint(ceil(low), int(high))
                    if param.kind == "int"
                    else self.rng.uniform(low, high)
                )
                values[param.name] = param.repair(value)
            else:
                values[param.name] = param.sample(self.rng)
        return MachineLearningAlgorithm(spec.name, values)

    def initialize_population(self) -> None:
        # Preserve discovered configurations, but always re-evaluate fitness.
        result: list[MachineLearningAlgorithm] = []
        seen: set[tuple[Any, ...]] = set()
        for previous in self.warm_start:
            if previous.algorithm not in self.algorithms:
                continue
            required = {p.name for p in self.algorithms[previous.algorithm].hyperparameters}
            if set(previous.hyperparameters) != required:
                continue
            cloned = previous.copy()
            cloned.fitness = None
            signature = candidate_signature(cloned)
            if signature in seen:
                continue
            result.append(cloned)
            seen.add(signature)
            if len(result) >= self.population_size:
                break
        while len(result) < self.population_size:
            result.append(self.randomly_generate_algorithm())
        self.population = result

    def save_version(self, path: str | Path) -> None:
        """Save transferable search knowledge as JSON (without executable code).

        The registry and its Python evaluation functions must be supplied on
        load. No trained neural-network weights are serialized here.
        """
        signature = [
            {
                "name": spec.name,
                "hyperparameters": [
                    {"name": p.name, "kind": p.kind, "low": p.low,
                     "high": p.high, "choices": list(p.choices)}
                    for p in spec.hyperparameters
                ],
            }
            for spec in self.algorithms.values()
        ]

        def encode_candidate(c: MachineLearningAlgorithm) -> dict[str, Any]:
            return {"algorithm": c.algorithm, "hyperparameters": c.hyperparameters.copy()}

        snapshot = {
            "format_version": 1,
            "version": self.version,
            "registry": signature,
            "settings": {
                "population_size": self.population_size,
                "top_units": self.top_units,
                "mutation_rate": self.mutation_rate,
                "generations": self.generations,
                "target_fitness": self.target_fitness,
                "local_search_top_k": self.local_search_top_k,
                "pso_iterations": self.pso_iterations,
                "immigration_rate": self.immigration_rate,
                "patience": self.patience,
                "tolerance": self.tolerance,
            },
            "full_range_probability": self.full_range_probability,
            "search_windows": self.search_windows,
            "warm_start": [encode_candidate(c) for c in self.warm_start],
            "prior_improvements": [encode_candidate(c) for c in self.prior_improvements],
        }
        Path(path).write_text(json.dumps(snapshot, indent=2, allow_nan=False) + "\n")

    @classmethod
    def load_version(
        cls, path: str | Path, algorithms: list[AlgorithmSpec]
    ) -> EvolvingGeneticAlgorithm:
        """Reconstruct a version with caller-supplied trusted evaluation functions."""
        payload = json.loads(Path(path).read_text())
        if payload.get("format_version") != 1:
            raise ValueError("Unsupported version snapshot format")
        registry = [
            {
                "name": spec.name,
                "hyperparameters": [
                    {"name": p.name, "kind": p.kind, "low": p.low,
                     "high": p.high, "choices": list(p.choices)}
                    for p in spec.hyperparameters
                ],
            }
            for spec in algorithms
        ]
        if payload.get("registry") != registry:
            raise ValueError("The supplied algorithm registry differs from the saved version")

        def decode_candidate(data: dict[str, Any]) -> MachineLearningAlgorithm:
            return MachineLearningAlgorithm(data["algorithm"], data["hyperparameters"])

        return cls(
            algorithms,
            version=payload["version"],
            warm_start=[decode_candidate(c) for c in payload["warm_start"]],
            prior_improvements=[decode_candidate(c) for c in payload["prior_improvements"]],
            search_windows=payload["search_windows"],
            full_range_probability=payload["full_range_probability"],
            **payload["settings"],
        )

    def diagnose_bottlenecks(self) -> RunDiagnostics:
        """Diagnose search stagnation and strong candidates on parameter edges."""
        if not self.population or not self.history:
            raise RuntimeError("Run generate_new_algorithm before diagnosing")
        lookback = min(self.patience, len(self.history) - 1)
        stalled = (
            lookback > 0
            and self.history[-lookback - 1] - self.history[-1] <= self.tolerance
        )
        champion = self.get_best_algorithm()
        edges = []
        for p in self.algorithms[champion.algorithm].hyperparameters:
            if p.kind in ("float", "int"):
                value = float(champion.hyperparameters[p.name])
                width = float(p.high - p.low)
                if min(value - p.low, p.high - value) <= 0.05 * width:
                    edges.append(f"{champion.algorithm}.{p.name}")
        return RunDiagnostics(
            stalled=stalled,
            generations_completed=len(self.history) - 1,
            final_target_distance=self.history[-1],
            boundary_parameters=tuple(edges),
        )

    def create_upgraded_version(
        self,
        problem: RecordingProblem,
        *,
        warm_start_count: int | None = None,
        budget_multiplier: float = 1.0,
        exploration_probability: float | None = None,
        adapt_if_stalled: bool = True,
    ) -> EvolvingGeneticAlgorithm:
        """Create a separate next-version optimizer; do not modify `self`.

        The archive provides prior discoveries. Numeric sampling windows shift
        toward promising ranges while retaining optional global exploration.
        A budget multiplier increases SEARCH WORK, not promised model accuracy.
        """
        if not isinstance(problem, RecordingProblem):
            raise TypeError("Use RecordingProblem to retain search discoveries")
        if problem.target_fitness != self.target_fitness:
            raise ValueError("Optimizer and archive must use the same target fitness")
        if self.algorithms != problem.algorithms:
            raise ValueError("The optimizer and problem registries must match")
        if budget_multiplier < 1:
            raise ValueError("budget_multiplier must be >= 1")
        if exploration_probability is None:
            exploration_probability = self.full_range_probability
        diagnostics = self.diagnose_bottlenecks()
        stalled = adapt_if_stalled and diagnostics.stalled
        next_mutation_rate = min(0.5, self.mutation_rate * 1.25) if stalled else self.mutation_rate
        next_immigration_rate = min(0.5, self.immigration_rate * 1.35) if stalled else self.immigration_rate
        if stalled:
            exploration_probability = min(0.75, exploration_probability + 0.10)
        seed_limit = warm_start_count or max(self.top_units, self.population_size // 2)
        if not 1 <= seed_limit <= self.population_size * budget_multiplier:
            raise ValueError("warm_start_count outside supported population budget")

        archive = problem.archive()
        if not archive:
            raise ValueError("First run the optimizer to collect candidates")
        # The best scored candidates, including improvements found by PSO and local search.
        seeds = [candidate.copy() for candidate in archive[:seed_limit]]
        # Carry forward all proven best-so-far discoveries as audit history; top
        # candidates are the actual next population seeds.
        windows = {name: settings.copy() for name, settings in self.search_windows.items()}
        for spec in self.algorithms.values():
            best_in_family = [x for x in archive if x.algorithm == spec.name][:5]
            if not best_in_family:
                continue
            for param in spec.hyperparameters:
                if param.kind not in ("float", "int"):
                    continue
                vals = [float(x.hyperparameters[param.name]) for x in best_in_family]
                width = float(param.high - param.low)
                # Widen around strong discoveries; never cross safe hard limits.
                margin = max(width * 0.10, (max(vals) - min(vals)) * 0.40)
                lo = max(float(param.low), min(vals) - margin)
                hi = min(float(param.high), max(vals) + margin)
                if param.kind == "int":
                    lo, hi = float(int(lo)), float(int(hi) + (hi % 1 > 0))
                    lo = max(lo, float(param.low))
                    hi = min(hi, float(param.high))
                if lo < hi:
                    windows.setdefault(spec.name, {})[param.name] = (lo, hi)

        next_population = max(self.population_size, ceil(self.population_size * budget_multiplier))
        next_generations = max(self.generations, ceil(self.generations * budget_multiplier))
        # Fresh RNG stream for a new run, independent of original mutable state.
        return EvolvingGeneticAlgorithm(
            list(self.algorithms.values()),
            version=self.version + 1,
            warm_start=seeds,
            prior_improvements=self.prior_improvements + [
                c.copy() for c in problem.improvement_history
            ],
            search_windows=windows,
            full_range_probability=exploration_probability,
            population_size=next_population,
            top_units=min(self.top_units, next_population),
            mutation_rate=next_mutation_rate,
            generations=next_generations,
            target_fitness=self.target_fitness,
            local_search_top_k=self.local_search_top_k,
            pso_iterations=self.pso_iterations,
            immigration_rate=next_immigration_rate,
            patience=self.patience,
            tolerance=self.tolerance,
            random_seed=self.rng.getrandbits(63),
        )


@dataclass
class EvolutionaryPair:
    """Both optimizer versions and the champion found in the first run."""
    original: EvolvingGeneticAlgorithm
    completed: EvolvingGeneticAlgorithm
    upgraded: EvolvingGeneticAlgorithm
    original_champion: MachineLearningAlgorithm
    improvements: tuple[MachineLearningAlgorithm, ...]


def evolve_and_branch(
    optimizer: EvolvingGeneticAlgorithm,
    problem: RecordingProblem,
    *,
    budget_multiplier: float = 1.0,
) -> EvolutionaryPair:
    """Run an original version, then branch a second version from discoveries.

    The original object (including population and RNG state) is left intact.
    A working copy completes the run; the upgraded object is independently runnable.
    """
    if problem.improvement_history or problem.archive():
        raise ValueError("Pass a fresh RecordingProblem for an isolated version cycle")
    completed = deepcopy(optimizer)
    winner = completed.generate_new_algorithm(problem)
    upgraded = completed.create_upgraded_version(problem, budget_multiplier=budget_multiplier)
    return EvolutionaryPair(
        original=optimizer,
        completed=completed,
        upgraded=upgraded,
        original_champion=winner.copy(),
        improvements=tuple(c.copy() for c in problem.improvement_history),
    )


def run_repeated_versions(
    optimizer: EvolvingGeneticAlgorithm,
    problem_factory,
    *,
    cycles: int,
    budget_multiplier: float = 1.0,
) -> list[EvolutionaryPair]:
    """Run successive optimizer versions, keeping each predecessor untouched.

    A fresh problem_factory() result isolates the measurements of each run.
    Use the same evaluation context for a controlled repeated search, or use
    a different one for a new task (old configurations are then re-evaluated).

    Note: a budget_multiplier greater than 1 increases search work
    geometrically; it does not promise geometric accuracy gains.
    """
    if cycles < 1:
        raise ValueError("cycles must be >= 1")
    versions = []
    current = optimizer
    for _ in range(cycles):
        pair = evolve_and_branch(
            current, problem_factory(), budget_multiplier=budget_multiplier
        )
        versions.append(pair)
        current = pair.upgraded
    return versions


if __name__ == "__main__":
    seed = np.random.default_rng(123)
    x = seed.normal(size=(180, 5))
    y = x @ np.array([1.5, -0.7, 0.3, 2.0, -1.2]) + 0.4
    y += seed.normal(0.0, 0.15, size=len(y))
    x = np.column_stack([x, np.ones(len(x))])
    context = {"train": (x[:130], y[:130]), "valid": (x[130:], y[130:])}

    specs = [
        AlgorithmSpec("Gradient Descent", (
            Hyperparameter("learning_rate", "float", 0.001, 0.15),
            Hyperparameter("epochs", "int", 40, 250),
        ), evaluate_gradient_descent),
        AlgorithmSpec("Momentum Gradient Descent", (
            Hyperparameter("learning_rate", "float", 0.001, 0.10),
            Hyperparameter("epochs", "int", 40, 250),
            # The *safe* legal range is larger than the initial preferred window.
            Hyperparameter("momentum", "float", 0.0, 0.99),
        ), evaluate_momentum),
        AlgorithmSpec("Ridge Regression", (
            Hyperparameter("alpha", "float", 0.0001, 5.0),
        ), evaluate_ridge),
    ]
    problem = RecordingProblem(specs, context, target_fitness=0.0)
    original = EvolvingGeneticAlgorithm(
        specs, version=1, population_size=24, top_units=6,
        generations=12, target_fitness=0.0, local_search_top_k=3,
        pso_iterations=3, random_seed=42,
        search_windows={"Momentum Gradient Descent": {"momentum": (0.0, 0.9)}},
    )
    pair = evolve_and_branch(original, problem, budget_multiplier=1.0)
    print("Original version:", pair.original.version)
    print("Original champion:", pair.original_champion.algorithm,
          pair.original_champion.fitness)
    print("Improvements recorded:", len(pair.improvements))
    print("Run diagnostics:", pair.completed.diagnose_bottlenecks())
    print("Unique evaluations:", problem.unique_evaluations)
    print("Upgraded version:", pair.upgraded.version)
    pair.upgraded.save_version(Path(__file__).with_name("example_upgraded_v2.json"))
    print("Previous candidates transferred:", len(pair.upgraded.warm_start))
    print("Upgraded search windows:", pair.upgraded.search_windows)
    successor_winner = pair.upgraded.generate_new_algorithm(problem)
    print("Upgraded champion:", successor_winner.algorithm, successor_winner.fitness)
    print("Original still untouched:", pair.original.version == 1 and not pair.original.population)
    print("Recorded improvements embedded in successor:", len(pair.upgraded.prior_improvements))
    fresh_problem = RecordingProblem(specs, context, target_fitness=0.0)
    next_pair = evolve_and_branch(pair.upgraded, fresh_problem)
    print("Next recursive upgrade version:", next_pair.upgraded.version)
