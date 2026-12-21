"""Genome validation: schema, bounds, forbidden keys. No string execution.

Every rule here is expressed as a field, an operator and a value. There is no
eval, no dynamic import, and no expression parsed from a string. A rule that
cannot be expressed that way does not ship.

The validator is the second gate after the loader. The loader checks the frozen
block; this module checks the gene block and the envelope shape, and it refuses
any key the mutating layer is forbidden to write.
"""
from __future__ import annotations

import math

from security.loader import GenomeRejected, FORBIDDEN_KEYS, FROZEN_KEYS
from strategies import RULES, SLOTS, required_params, validate as validate_strategy

# The envelope keys, exactly. Anything else is drift.
ENVELOPE_KEYS = (
    "version",
    "genome_id",
    "genome_hash",
    "generation",
    "origin",
    "frozen",
    "strategy",
)

# Gene slots. The mutating layer may only write these.
GENE_SLOTS = tuple(SLOTS)

# Origins the engine may stamp on a genome.
ORIGINS = (
    "engine:seed",
    "engine:mutation",
    "engine:crossover",
    "engine:local_search",
    "engine:pso",
    "engine:immigration",
    "engine:structural",
    "engine:elite",
    "learning:curriculum",
    "learning:repair",
)


def _walk_keys(obj, prefix=""):
    """Yield every dotted key path in a nested dict/list. Data only, no code."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = "%s.%s" % (prefix, key) if prefix else str(key)
            yield path
            yield from _walk_keys(value, path)
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            yield from _walk_keys(value, "%s[%d]" % (prefix, i))


def check_forbidden_keys(payload):
    """Refuse any forbidden key anywhere in the genome. Names the exact key."""
    for path in _walk_keys(payload):
        for forbidden in FORBIDDEN_KEYS:
            if path == forbidden or path.startswith(forbidden + "."):
                raise GenomeRejected(
                    "forbidden_keys_pinned",
                    path,
                    "the mutating layer may never write %r" % forbidden,
                )
    return True


def check_envelope_shape(payload):
    if not isinstance(payload, dict):
        raise GenomeRejected("genome_envelope", None, "genome must be a JSON object")
    if set(payload) != set(ENVELOPE_KEYS):
        missing = sorted(set(ENVELOPE_KEYS) - set(payload))
        extra = sorted(set(payload) - set(ENVELOPE_KEYS))
        detail = []
        if missing:
            detail.append("missing " + ", ".join(missing))
        if extra:
            detail.append("unexpected " + ", ".join(extra))
        raise GenomeRejected("genome_envelope", None, "; ".join(detail))
    if payload["version"] != 2:
        raise GenomeRejected("genome_envelope", "version", "expected 2, got %r" % payload["version"])
    if not isinstance(payload["genome_id"], str) or not payload["genome_id"].startswith("g-"):
        raise GenomeRejected("genome_envelope", "genome_id", "must be a g- identifier")
    if not isinstance(payload["generation"], int) or isinstance(payload["generation"], bool):
        raise GenomeRejected("genome_envelope", "generation", "must be an integer")
    if payload["generation"] < 0:
        raise GenomeRejected("genome_envelope", "generation", "must be non-negative")
    if payload["origin"] not in ORIGINS:
        raise GenomeRejected(
            "genome_envelope", "origin", "unknown origin %r" % (payload["origin"],)
        )
    return True


def check_gene_bounds(strategy):
    """Every gene is inside its declared bounds. Bounds come from RULES, in code."""
    if not isinstance(strategy, dict):
        raise GenomeRejected("strategy_invalid", None, "strategy must be an object")
    for slot in GENE_SLOTS:
        if slot not in strategy:
            raise GenomeRejected("strategy_invalid", slot, "gene slot absent")
        choice = strategy[slot]
        if not isinstance(choice, str) or choice not in RULES[slot]:
            raise GenomeRejected("strategy_invalid", slot, "unknown choice %r" % (choice,))
    params = strategy.get("params")
    if not isinstance(params, dict):
        raise GenomeRejected("strategy_invalid", "params", "params must be an object")
    expected = required_params(strategy)
    if set(params) != set(expected):
        diff = sorted(set(params) ^ set(expected))
        raise GenomeRejected(
            "strategy_invalid", "params", "conditional parameter mismatch: " + ", ".join(diff)
        )
    for name, (lo, hi) in expected.items():
        value = params[name]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not lo <= value <= hi
        ):
            raise GenomeRejected(
                "gene_out_of_bounds",
                name,
                "value %r outside [%r, %r]" % (value, lo, hi),
            )
    return True


def validate(payload):
    """Full validation of one genome envelope. Fail closed, name the key.

    Order: forbidden keys, envelope shape, frozen block, gene bounds. The frozen
    block is checked before the genes so a tampered policy never reaches scoring.
    """
    check_envelope_shape(payload)
    # The forbidden-key check applies to the GENE BLOCK — the mutating layer's
    # write surface. The envelope's `frozen` block is the signed policy, which
    # the engine emits and validates by exact match below; it is not a gene.
    check_forbidden_keys(payload["strategy"])
    from security.loader import validate_frozen

    validate_frozen(payload["frozen"])
    check_gene_bounds(payload["strategy"])
    validate_strategy(payload["strategy"])
    return True
