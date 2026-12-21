"""Hybrid genetic algorithm for algorithm selection and hyperparameter tuning.

Requires NumPy. All candidates are scored by distance to target_fitness.
The example at the bottom fits several linear regression approaches.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
import random
from typing import Any, Callable

import numpy as np


@dataclass(frozen=True)
class Hyperparameter:
    name: str
    kind: str  # "float", "int", or "choice"
    low: float | int | None = None
    high: float | int | None = None
    choices: tuple[Any, ...] = ()

    def __post_init__(self) -> None:
        if self.kind == "choice":
            if not self.choices:
                raise ValueError(f"{self.name}: choices cannot be empty")
        elif self.kind in ("float", "int"):
            if self.low is None or self.high is None or self.low >= self.high:
                raise ValueError(f"{self.name}: invalid numeric range")
            if self.kind == "int" and (
                not isinstance(self.low, int) or not isinstance(self.high, int)
            ):
                raise TypeError(f"{self.name}: integer bounds required")
        else:
            raise ValueError(f"{self.name}: unsupported kind {self.kind!r}")

    def sample(self, rng: random.Random) -> Any:
        if self.kind == "choice":
            return rng.choice(self.choices)
        if self.kind == "int":
            return rng.randint(self.low, self.high)
        return rng.uniform(self.low, self.high)

    def repair(self, value: Any) -> Any:
        if self.kind == "choice":
            return value if value in self.choices else self.choices[0]
        value = max(self.low, min(self.high, float(value)))
        return int(round(value)) if self.kind == "int" else value

    def perturb(self, value: Any, rng: random.Random, scale: float) -> Any:
        if self.kind == "choice":
            options = [x for x in self.choices if x != value]
            return rng.choice(options) if options else value
        width = self.high - self.low
        candidate = self.repair(value + rng.uniform(-scale, scale) * width)
        if self.kind == "int" and candidate == value and self.high > self.low:
            options = [x for x in (value - 1, value + 1) if self.low <= x <= self.high]
            return rng.choice(options) if options else value
        return candidate


@dataclass(frozen=True)
class AlgorithmSpec:
    name: str
    hyperparameters: tuple[Hyperparameter, ...]
    evaluation_function: Callable[[Any, dict[str, Any]], float]

    def __post_init__(self) -> None:
        names = [p.name for p in self.hyperparameters]
        if len(names) != len(set(names)):
            raise ValueError(f"{self.name}: duplicate hyperparameter names")


@dataclass
class MachineLearningAlgorithm:
    algorithm: str
    hyperparameters: dict[str, Any]
    fitness: float | None = None

    def copy(self) -> MachineLearningAlgorithm:
        return MachineLearningAlgorithm(
            self.algorithm, self.hyperparameters.copy(), self.fitness
        )


class Problem:
    """Holds task data and maps algorithm names to evaluation functions."""

    def __init__(
        self,
        algorithms: list[AlgorithmSpec],
        context: Any,
        cache_evaluations: bool = True,
    ) -> None:
        self.algorithms = {spec.name: spec for spec in algorithms}
        if len(self.algorithms) != len(algorithms) or not algorithms:
            raise ValueError("Algorithm names must be unique and nonempty")
        self.context = context
        self.cache_evaluations = cache_evaluations
        self._cache: dict[tuple[Any, ...], float] = {}

    def validate_hyperparameters(self, candidate: MachineLearningAlgorithm) -> None:
        spec = self.algorithms[candidate.algorithm]
        candidate.hyperparameters = {
            p.name: p.repair(candidate.hyperparameters[p.name])
            for p in spec.hyperparameters
        }
        candidate.fitness = None

    def fitness_function(self, candidate: MachineLearningAlgorithm) -> float:
        if candidate.fitness is not None:
            return candidate.fitness
        spec = self.algorithms[candidate.algorithm]
        key = (candidate.algorithm, tuple(
            (p.name, candidate.hyperparameters[p.name]) for p in spec.hyperparameters
        ))
        if self.cache_evaluations and key in self._cache:
            candidate.fitness = self._cache[key]
            return candidate.fitness
        result = float(spec.evaluation_function(self.context, candidate.hyperparameters))
        if not isfinite(result):
            raise ValueError(f"Nonfinite fitness for {candidate.algorithm}: {result}")
        candidate.fitness = result
        if self.cache_evaluations:
            self._cache[key] = result
        return result


def distance(fitness: float, target_fitness: float) -> float:
    return abs(fitness - target_fitness)


def local_search_function(
    candidate_solution: MachineLearningAlgorithm,
    problem: Problem,
    target_fitness: float,
    rng: random.Random,
    max_iterations: int = 10,
    step_size: float = 0.05,
) -> MachineLearningAlgorithm:
    """Accept only improvements; never modify the input candidate."""
    current = candidate_solution.copy()
    problem.fitness_function(current)
    specs = problem.algorithms[current.algorithm].hyperparameters
    if not specs:
        return current

    for _ in range(max_iterations):
        neighbor = current.copy()
        param = rng.choice(specs)
        neighbor.hyperparameters[param.name] = param.perturb(
            neighbor.hyperparameters[param.name], rng, step_size
        )
        if neighbor.hyperparameters == current.hyperparameters:
            continue
        problem.validate_hyperparameters(neighbor)
        problem.fitness_function(neighbor)
        if distance(neighbor.fitness, target_fitness) < distance(current.fitness, target_fitness):
            current = neighbor
    return current


def pso_function(
    population: list[MachineLearningAlgorithm],
    problem: Problem,
    target_fitness: float,
    rng: random.Random,
    max_iterations: int = 5,
    inertia: float = 0.7,
    cognitive: float = 1.5,
    social: float = 1.5,
) -> list[MachineLearningAlgorithm]:
    """Use PSO within each algorithm family on numeric parameters only."""
    particles = [p.copy() for p in population]
    for particle in particles:
        problem.fitness_function(particle)
    personal_bests = [p.copy() for p in particles]

    groups: dict[str, list[int]] = {}
    for i, particle in enumerate(particles):
        groups.setdefault(particle.algorithm, []).append(i)

    for name, indices in groups.items():
        params = [p for p in problem.algorithms[name].hyperparameters
                  if p.kind in ("float", "int")]
        if len(indices) < 2 or not params:
            continue
        lows = np.array([p.low for p in params], dtype=float)
        highs = np.array([p.high for p in params], dtype=float)
        speed_limits = 0.2 * (highs - lows)
        velocities = {i: np.zeros(len(params)) for i in indices}

        for _ in range(max_iterations):
            best_idx = min(indices, key=lambda i: distance(
                personal_bests[i].fitness, target_fitness
            ))
            global_position = np.array([
                personal_bests[best_idx].hyperparameters[p.name] for p in params
            ], dtype=float)

            for i in indices:
                current = particles[i]
                pos = np.array([current.hyperparameters[p.name] for p in params], dtype=float)
                personal_pos = np.array([
                    personal_bests[i].hyperparameters[p.name] for p in params
                ], dtype=float)
                r1 = np.array([rng.random() for _ in params])
                r2 = np.array([rng.random() for _ in params])
                velocities[i] = np.clip(
                    inertia * velocities[i]
                    + cognitive * r1 * (personal_pos - pos)
                    + social * r2 * (global_position - pos),
                    -speed_limits, speed_limits,
                )
                new_pos = np.clip(pos + velocities[i], lows, highs)
                updated = current.copy()
                for param, value in zip(params, new_pos):
                    updated.hyperparameters[param.name] = param.repair(value)
                if updated.hyperparameters == current.hyperparameters:
                    continue
                problem.validate_hyperparameters(updated)
                problem.fitness_function(updated)
                particles[i] = updated
                if distance(updated.fitness, target_fitness) < distance(
                    personal_bests[i].fitness, target_fitness
                ):
                    personal_bests[i] = updated.copy()

    return personal_bests  # Never discard a particle's best observed position.


class GeneticAlgorithm:
    def __init__(
        self,
        algorithms: list[AlgorithmSpec],
        population_size: int = 40,
        top_units: int = 8,
        mutation_rate: float = 0.15,
        generations: int = 20,
        target_fitness: float = 0.0,
        local_search_top_k: int = 4,
        pso_iterations: int = 4,
        immigration_rate: float = 0.10,
        patience: int = 8,
        tolerance: float = 1e-8,
        random_seed: int | None = None,
    ) -> None:
        if not algorithms or len({a.name for a in algorithms}) != len(algorithms):
            raise ValueError("Provide algorithms with distinct names")
        if not (2 <= top_units <= population_size):
            raise ValueError("Require 2 <= top_units <= population_size")
        if generations < 0 or pso_iterations < 0 or local_search_top_k < 0:
            raise ValueError("Iteration counts must be nonnegative")
        if patience < 1 or tolerance < 0:
            raise ValueError("Patience must be positive and tolerance nonnegative")
        if not (0 <= mutation_rate <= 1 and 0 <= immigration_rate <= 1):
            raise ValueError("Rates must be in [0, 1]")
        self.algorithms = {a.name: a for a in algorithms}
        self.population_size = population_size
        self.top_units = top_units
        self.mutation_rate = mutation_rate
        self.generations = generations
        self.target_fitness = target_fitness
        self.local_search_top_k = local_search_top_k
        self.pso_iterations = pso_iterations
        self.immigration_rate = immigration_rate
        self.patience = patience
        self.tolerance = tolerance
        self.rng = random.Random(random_seed)
        self.min_crossover_probability = 0.2
        self.max_crossover_probability = 0.9
        self.crossover_probability = 0.5
        self.population: list[MachineLearningAlgorithm] = []
        self.history: list[float] = []

    def randomly_generate_algorithm(self) -> MachineLearningAlgorithm:
        spec = self.rng.choice(list(self.algorithms.values()))
        return MachineLearningAlgorithm(spec.name, {
            p.name: p.sample(self.rng) for p in spec.hyperparameters
        })

    def initialize_population(self) -> None:
        self.population = [self.randomly_generate_algorithm()
                           for _ in range(self.population_size)]

    def evaluate_population(self, problem: Problem) -> None:
        for candidate in self.population:
            problem.fitness_function(candidate)

    def selection(self) -> list[MachineLearningAlgorithm]:
        return sorted(self.population, key=lambda p: distance(
            p.fitness, self.target_fitness
        ))[:self.top_units]

    def calculate_population_diversity(self, sample_pairs: int = 150) -> float:
        if len(self.population) < 2:
            return 0.0
        total = 0.0
        for _ in range(sample_pairs):
            a, b = self.rng.sample(self.population, 2)
            if a.algorithm != b.algorithm:
                total += 1.0
                continue
            params = self.algorithms[a.algorithm].hyperparameters
            if not params:
                continue
            differences = []
            for param in params:
                av, bv = a.hyperparameters[param.name], b.hyperparameters[param.name]
                if param.kind == "choice":
                    differences.append(float(av != bv))
                else:
                    differences.append(abs(av - bv) / (param.high - param.low))
            total += sum(differences) / len(differences)
        return total / sample_pairs

    def adjust_crossover_probability(self, diversity: float) -> None:
        self.crossover_probability = (
            self.min_crossover_probability
            + (self.max_crossover_probability - self.min_crossover_probability)
            * min(1.0, max(0.0, diversity))
        )

    def adaptive_crossover(
        self, parent_a: MachineLearningAlgorithm, parent_b: MachineLearningAlgorithm
    ) -> MachineLearningAlgorithm:
        if parent_a.algorithm != parent_b.algorithm:
            raise ValueError("Cannot cross incompatible algorithm families")
        return MachineLearningAlgorithm(parent_a.algorithm, {
            p.name: self.rng.choice((parent_a.hyperparameters[p.name],
                                     parent_b.hyperparameters[p.name]))
            for p in self.algorithms[parent_a.algorithm].hyperparameters
        })

    def mutate_algorithm(self, candidate: MachineLearningAlgorithm) -> None:
        for param in self.algorithms[candidate.algorithm].hyperparameters:
            if self.rng.random() < self.mutation_rate:
                candidate.hyperparameters[param.name] = param.perturb(
                    candidate.hyperparameters[param.name], self.rng, 0.15
                )
                candidate.fitness = None

    def create_next_generation(self, winners: list[MachineLearningAlgorithm]) -> None:
        # Keep elite copies untouched; evolve the remaining population.
        next_generation = [p.copy() for p in winners]
        while len(next_generation) < self.population_size:
            if self.rng.random() < self.immigration_rate:
                child = self.randomly_generate_algorithm()
            else:
                parent_a = self.rng.choice(winners)
                compatible = [p for p in winners if p is not parent_a
                              and p.algorithm == parent_a.algorithm]
                if compatible and self.rng.random() < self.crossover_probability:
                    child = self.adaptive_crossover(parent_a, self.rng.choice(compatible))
                else:
                    child = parent_a.copy()
                self.mutate_algorithm(child)
            next_generation.append(child)
        self.population = next_generation

    def evolve_population(self, problem: Problem) -> None:
        diversity = self.calculate_population_diversity()
        self.adjust_crossover_probability(diversity)
        self.create_next_generation(self.selection())
        self.evaluate_population(problem)

        ranked_indices = sorted(range(len(self.population)), key=lambda i: distance(
            self.population[i].fitness, self.target_fitness
        ))
        for i in ranked_indices[:self.local_search_top_k]:
            self.population[i] = local_search_function(
                self.population[i], problem, self.target_fitness, self.rng
            )
        if self.pso_iterations:
            self.population = pso_function(
                self.population, problem, self.target_fitness, self.rng,
                max_iterations=self.pso_iterations,
            )
        self.evaluate_population(problem)

    def get_best_algorithm(self) -> MachineLearningAlgorithm:
        if not self.population:
            raise RuntimeError("Population has not been initialized")
        return min(self.population, key=lambda p: distance(
            p.fitness, self.target_fitness
        )).copy()

    def generate_new_algorithm(self, problem: Problem) -> MachineLearningAlgorithm:
        if self.algorithms != problem.algorithms:
            raise ValueError("The GA and problem must use the same algorithm registry")
        self.initialize_population()
        self.evaluate_population(problem)
        best = self.get_best_algorithm()
        best_distance = distance(best.fitness, self.target_fitness)
        self.history = [best_distance]
        unchanged = 0
        for _ in range(self.generations):
            if best_distance <= self.tolerance:
                break
            self.evolve_population(problem)
            current = self.get_best_algorithm()
            current_distance = distance(current.fitness, self.target_fitness)
            if best_distance - current_distance > self.tolerance:
                best, best_distance = current, current_distance
                unchanged = 0
            else:
                unchanged += 1
                if current_distance < best_distance:
                    best, best_distance = current, current_distance
            self.history.append(best_distance)
            if unchanged >= self.patience:
                break
        return best


# Standalone demonstration: optimize three actual linear-regression approaches.
def evaluate_gradient_descent(context: dict, params: dict) -> float:
    x_train, y_train = context["train"]
    x_valid, y_valid = context["valid"]
    weights = np.zeros(x_train.shape[1])
    for _ in range(params["epochs"]):
        gradient = 2.0 * x_train.T @ (x_train @ weights - y_train) / len(y_train)
        weights -= params["learning_rate"] * gradient
    return float(np.mean((x_valid @ weights - y_valid) ** 2))


def evaluate_momentum(context: dict, params: dict) -> float:
    x_train, y_train = context["train"]
    x_valid, y_valid = context["valid"]
    weights = np.zeros(x_train.shape[1])
    velocity = np.zeros_like(weights)
    for _ in range(params["epochs"]):
        gradient = 2.0 * x_train.T @ (x_train @ weights - y_train) / len(y_train)
        velocity = params["momentum"] * velocity + gradient
        weights -= params["learning_rate"] * velocity
    return float(np.mean((x_valid @ weights - y_valid) ** 2))


def evaluate_ridge(context: dict, params: dict) -> float:
    x_train, y_train = context["train"]
    x_valid, y_valid = context["valid"]
    regularizer = np.eye(x_train.shape[1])
    regularizer[-1, -1] = 0.0  # Do not regularize the intercept.
    weights = np.linalg.solve(
        x_train.T @ x_train + params["alpha"] * regularizer,
        x_train.T @ y_train,
    )
    return float(np.mean((x_valid @ weights - y_valid) ** 2))


if __name__ == "__main__":
    seed = np.random.default_rng(123)
    x = seed.normal(size=(180, 5))
    y = x @ np.array([1.5, -0.7, 0.3, 2.0, -1.2]) + 0.4
    y += seed.normal(0.0, 0.15, size=len(y))
    x = np.column_stack([x, np.ones(len(x))])
    context = {"train": (x[:130], y[:130]), "valid": (x[130:], y[130:])}

    algorithms = [
        AlgorithmSpec("Gradient Descent", (
            Hyperparameter("learning_rate", "float", 0.001, 0.15),
            Hyperparameter("epochs", "int", 40, 250),
        ), evaluate_gradient_descent),
        AlgorithmSpec("Momentum Gradient Descent", (
            Hyperparameter("learning_rate", "float", 0.001, 0.10),
            Hyperparameter("epochs", "int", 40, 250),
            Hyperparameter("momentum", "float", 0.0, 0.9),
        ), evaluate_momentum),
        AlgorithmSpec("Ridge Regression", (
            Hyperparameter("alpha", "float", 0.0001, 5.0),
        ), evaluate_ridge),
    ]
    problem = Problem(algorithms, context)
    ga = GeneticAlgorithm(
        algorithms, population_size=24, top_units=6, generations=12,
        target_fitness=0.0, local_search_top_k=3, pso_iterations=3,
        random_seed=42,
    )
    winner = ga.generate_new_algorithm(problem)
    print("Best algorithm:", winner.algorithm)
    print("Hyperparameters:", winner.hyperparameters)
    print("Validation MSE:", round(winner.fitness, 6))
    print("Generations completed:", len(ga.history) - 1)
