"""Lineage and reproducibility: every genome reconstructable from its record.

A genome is reconstructable from (seed, parents, operators). This module stores
that record and can replay it: given the same seed and the same parent genomes,
`replay` reproduces the child byte-for-byte. If it does not, the run is invalid.

The lineage file is append-only JSONL. It is a record, not a cache: the engine's
only write target is the genome registry, and the lineage file is part of that
registry's audit trail.
"""
from __future__ import annotations

import copy
import json
import os
import random
from pathlib import Path

from evo import operators


def _atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)


def _encode_state(state):
    """Serialise a random.Random state to JSON-safe data (no pickle)."""
    version, internal, gauss = state
    return {"version": version, "internal": list(internal), "gauss": gauss}


def _decode_state(encoded):
    """Rebuild a random.Random state from its JSON-safe form."""
    return (encoded["version"], tuple(encoded["internal"]), encoded["gauss"])


class Lineage:
    """Append-only lineage record for one run."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.records = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self.records.append(json.loads(line))

    def append(self, record):
        self.records.append(record)
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(record, sort_keys=True, allow_nan=False) + "\n")
            out.flush()
            os.fsync(out.fileno())

    def for_generation(self, generation):
        return [r for r in self.records if r.get("generation") == generation]

    def table(self, generation=None):
        """A lineage table: id, parents, operators, status, score."""
        rows = self.records if generation is None else self.for_generation(generation)
        out = []
        for r in rows:
            ops = r.get("operators", [])
            out.append(
                {
                    "genome_id": r.get("genome_id"),
                    "generation": r.get("generation"),
                    "parents": r.get("parents", []),
                    "operators": ",".join(o.get("op", "?") for o in ops) or "seed",
                    "status": r.get("status"),
                    "score": r.get("score"),
                    "failed_vetoes": ",".join(r.get("failed_vetoes", [])),
                }
            )
        return out


def record_child(genome_id, generation, parents, operators_applied, seed, status,
                 score=None, failed_vetoes=None, repairs=None, origin=None,
                 rng_state=None):
    """Build one lineage record. Everything needed to replay the child."""
    return {
        "genome_id": genome_id,
        "generation": int(generation),
        "parents": list(parents),
        "operators": list(operators_applied),
        "seed": int(seed),
        "status": status,
        "score": score,
        "failed_vetoes": list(failed_vetoes or []),
        "repairs": list(repairs or []),
        "origin": origin,
        "rng_state": rng_state,
    }


def replay(record, parent_specs, seed=None):
    """Reconstruct a child from its lineage record. Byte-identical or it fails.

    `parent_specs` is a list of the parent gene blocks, in the order the record
    names them. The RNG is seeded from the record, so the same record always
    produces the same child.
    """
    rng = random.Random(record["seed"] if seed is None else seed)
    # REPRODUCIBILITY FIX (QUANT, 2026-11-06): the record now carries the RNG
    # state captured immediately before the operator ran. Without it, replay
    # started from a fresh stream and could not reproduce a child that was bred
    # after the loop's RNG had already consumed draws. See PATCHES.md.
    state = record.get("rng_state")
    if state is not None:
        rng.setstate(_decode_state(state))
    ops = record.get("operators", [])
    if record.get("origin") == "engine:elite":
        # An elite is carried forward unchanged: it IS its parent.
        if not parent_specs:
            raise ValueError("elite record needs its source genome")
        return copy.deepcopy(parent_specs[0])
    if not ops:
        # A seed genome: regenerate from the same RNG stream.
        return operators.random_genome(rng)

    first = ops[0].get("op")
    if first == "slot_crossover":
        if len(parent_specs) < 2:
            raise ValueError("crossover record needs two parents")
        child, _ = operators.crossover(parent_specs[0], parent_specs[1], rng)
        return child
    if first in ("structural", "perturb"):
        if not parent_specs:
            raise ValueError("mutation record needs a parent")
        child, _ = operators.mutate(parent_specs[0], rng)
        return child
    if first == "local_search":
        if not parent_specs:
            raise ValueError("local-search record needs a parent")
        neighbours = operators.local_search(parent_specs[0], rng)
        return neighbours[0][0] if neighbours else copy.deepcopy(parent_specs[0])
    if first == "pso":
        # DETERMINISM/REPRODUCIBILITY FIX (QUANT, 2026-11-06): the PSO branch was
        # missing, so a PSO-derived genome could not be reconstructed from its
        # lineage record at all. The loop breeds PSO children as
        # `pso_step(parent, {}, parent, best, rng)` with parents=[parent, best],
        # so the same call is replayed here. See PATCHES.md.
        if len(parent_specs) < 2:
            raise ValueError("pso record needs a particle and a global best")
        child, _velocity, _record = operators.pso_step(
            parent_specs[0], {}, parent_specs[0], parent_specs[1], rng
        )
        return child
    raise ValueError("unknown operator in lineage record: %r" % (first,))


def verify_reproducible(record, parent_specs, expected_child):
    """Replay a record twice and compare to the recorded child. Raises on drift."""
    a = replay(record, parent_specs)
    b = replay(record, parent_specs)
    if json.dumps(a, sort_keys=True) != json.dumps(b, sort_keys=True):
        raise ValueError("replay is not deterministic for %s" % record.get("genome_id"))
    if expected_child is not None:
        if json.dumps(a, sort_keys=True) != json.dumps(expected_child, sort_keys=True):
            raise ValueError(
                "replay does not reproduce %s" % record.get("genome_id")
            )
    return True
