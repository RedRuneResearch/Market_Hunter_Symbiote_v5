"""Mutation and crossover operators, with bounds enforced in code.

Determinism is a requirement, not a nicety. Same seed, same parents, same
operators must produce byte-identical offspring. Every operator takes an
explicit `random.Random` instance and never touches global RNG state, so a run
is reproducible from its recorded seed.

Bounds are enforced in code, from `strategies.RULES`, not from anything a
genome can carry. A mutation that would leave a bound is repaired, not clamped
silently: the repair is recorded so the lineage can show it happened.

Structural evolution is preserved: a mutation may change a gene SLOT (which
signal, which filter, which sizing, which exit), not only a numeric parameter.
"""
from __future__ import annotations

import copy
import random

from strategies import RULES, SLOTS, required_params
from security.loader import GenomeRejected

INTEGER_FIELDS = {
    "signal.wallets",
    "signal.minutes",
    "signal.trend_bars",
    "signal.range_bars",
    "signal.bars",
    "signal.lookback",
    "filter.bars",
}


def _repair(name, value, bounds):
    """Repair one parameter into its declared bounds. Returns (value, repaired)."""
    lo, hi = bounds
    if name in INTEGER_FIELDS:
        value = int(round(value))
        lo, hi = int(round(lo)), int(round(hi))
    if value < lo:
        return lo, True
    if value > hi:
        return hi, True
    return value, False


def _sample_params(selection, rng):
    """Sample every parameter a selection requires, inside its bounds."""
    out = {}
    for name, (lo, hi) in required_params(selection).items():
        if name in INTEGER_FIELDS:
            out[name] = rng.randint(int(round(lo)), int(round(hi)))
        else:
            out[name] = rng.uniform(lo, hi)
    return out


def random_genome(rng):
    """A fresh random genome. The seed operator."""
    selection = {slot: rng.choice(sorted(RULES[slot])) for slot in SLOTS}
    return {**selection, "params": _sample_params(selection, rng)}


def mutate(spec, rng, rate=0.25, structural_rate=0.10):
    """Mutate one genome. Returns (child, record).

    `record` names every operator applied, so the lineage is reconstructable.
    """
    child = copy.deepcopy(spec)
    record = {"operators": [], "repairs": []}

    # Structural mutation: change a gene slot, then resample its parameters.
    if rng.random() < structural_rate:
        slot = rng.choice(list(SLOTS))
        options = [v for v in sorted(RULES[slot]) if v != child[slot]]
        if options:
            old = child[slot]
            child[slot] = rng.choice(options)
            record["operators"].append(
                {"op": "structural", "slot": slot, "from": old, "to": child[slot]}
            )
            child["params"] = _sample_params(child, rng)
            record["operators"].append({"op": "resample_params", "slot": slot})

    # Numeric mutation: perturb each parameter with probability `rate`.
    bounds = required_params(child)
    for name, (lo, hi) in bounds.items():
        if rng.random() >= rate:
            continue
        width = hi - lo
        step = rng.uniform(-0.15, 0.15) * width
        new_value, repaired = _repair(name, child["params"][name] + step, (lo, hi))
        if new_value == child["params"][name]:
            continue
        record["operators"].append(
            {"op": "perturb", "gene": name, "from": child["params"][name], "to": new_value}
        )
        if repaired:
            record["repairs"].append({"gene": name, "clamped_to": new_value})
        child["params"][name] = new_value

    return child, record


def crossover(parent_a, parent_b, rng):
    """Recombine two genomes. Returns (child, record).

    Structural crossover: each slot is taken from one parent. Parameters are
    taken per-gene from whichever parent supplies the slot, then resampled for
    any slot that changed family so the conditional parameter set stays valid.
    """
    a = copy.deepcopy(parent_a)
    b = copy.deepcopy(parent_b)
    record = {"operators": [], "parents": [None, None]}

    selection = {}
    for slot in SLOTS:
        source = rng.choice(("a", "b"))
        selection[slot] = a[slot] if source == "a" else b[slot]
        record["operators"].append({"op": "slot_crossover", "slot": slot, "from": source})

    params = {}
    for name, (lo, hi) in required_params(selection).items():
        slot = name.split(".", 1)[0]
        candidates = []
        for parent in (a, b):
            if parent[slot] == selection[slot] and name in parent["params"]:
                candidates.append(parent["params"][name])
        if candidates:
            value = rng.choice(candidates)
            value, repaired = _repair(name, value, (lo, hi))
            params[name] = value
            if repaired:
                record["repairs"].append({"gene": name, "clamped_to": value})
        else:
            params[name] = _sample_params(selection, rng)[name]
            record["operators"].append({"op": "resample_gene", "gene": name})

    child = {**selection, "params": params}
    return child, record


def local_search(spec, rng, steps=6, step_scale=0.05):
    """One local-search walk. Returns a list of (candidate, record) neighbours.

    The caller scores them; this operator only proposes. Bounds are enforced
    here, so a neighbour can never leave the legal box.
    """
    out = []
    bounds = required_params(spec)
    for _ in range(steps):
        child = copy.deepcopy(spec)
        name = rng.choice(sorted(bounds))
        lo, hi = bounds[name]
        width = hi - lo
        step = rng.uniform(-step_scale, step_scale) * width
        new_value, repaired = _repair(name, child["params"][name] + step, (lo, hi))
        if new_value == child["params"][name]:
            continue
        record = {
            "operators": [{"op": "local_search", "gene": name,
                           "from": child["params"][name], "to": new_value}],
            "repairs": [{"gene": name, "clamped_to": new_value}] if repaired else [],
        }
        child["params"][name] = new_value
        out.append((child, record))
    return out


def pso_step(particle, velocity, personal_best, global_best, rng,
             inertia=0.7, cognitive=1.5, social=1.5):
    """One PSO update on the numeric genes. Returns (child, new_velocity, record).

    PSO is preserved from the original engine. It operates on numeric genes
    only; structural genes are untouched. Bounds are enforced after the update.
    """
    child = copy.deepcopy(particle)
    bounds = required_params(child)
    new_velocity = {}
    record = {"operators": [], "repairs": []}
    for name, (lo, hi) in bounds.items():
        width = hi - lo
        # The global best may carry a different structural selection, so it may
        # not have this gene. Absent means no social pull for this gene, not a
        # crash: PSO operates on the genes the two particles share.
        gb = global_best["params"].get(name, child["params"][name])
        pb = personal_best["params"].get(name, child["params"][name])
        v = (
            inertia * velocity.get(name, 0.0)
            + cognitive * rng.random() * (pb - child["params"][name])
            + social * rng.random() * (gb - child["params"][name])
        )
        # Speed limit: 20% of the range, as in the original implementation.
        limit = 0.2 * width
        v = max(-limit, min(limit, v))
        new_velocity[name] = v
        new_value, repaired = _repair(name, child["params"][name] + v, (lo, hi))
        if new_value != child["params"][name]:
            record["operators"].append(
                {"op": "pso", "gene": name, "from": child["params"][name], "to": new_value}
            )
            if repaired:
                record["repairs"].append({"gene": name, "clamped_to": new_value})
            child["params"][name] = new_value
    return child, new_velocity, record


def assert_in_bounds(spec):
    """Raise if any gene is outside its declared bounds. Used by tests."""
    for name, (lo, hi) in required_params(spec).items():
        value = spec["params"][name]
        if not lo <= value <= hi:
            raise GenomeRejected(
                "gene_out_of_bounds", name, "value %r outside [%r, %r]" % (value, lo, hi)
            )
    return True
