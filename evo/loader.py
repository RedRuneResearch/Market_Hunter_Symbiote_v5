"""Genome loader: load, validate, fail closed.

The loader validates BEFORE it scores. A genome with a modified frozen block is
rejected with a specific error naming the key, and never reaches the fitness
function.

The genome is DATA, never code. There is no eval, no dynamic import, and no
expression parsed from a string anywhere in this module. If a rule cannot be
expressed as a field, operator and value, it does not ship.

No network calls. The only imports are the standard library and the sealed
policy layer.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from security.loader import (
    GenomeRejected,
    FROZEN_KEYS,
    FORBIDDEN_KEYS,
    validate_genome,
    validate_frozen,
    package_strategy,
    genome_hash,
    digest,
    verify_policy_pin,
)
from strategies import validate as validate_strategy, required_params, RULES, SLOTS

__all__ = [
    "GenomeRejected",
    "FROZEN_KEYS",
    "FORBIDDEN_KEYS",
    "load_genome",
    "load_genome_file",
    "load_registry",
    "validate_genome",
    "validate_frozen",
    "package_strategy",
    "genome_hash",
    "digest",
    "verify_policy_pin",
    "validate_strategy",
    "required_params",
    "RULES",
    "SLOTS",
]


def load_genome(payload):
    """Load one genome envelope from a dict. Fail closed.

    Order is deliberate: the frozen block is validated first, so a tampered
    policy is refused before any gene is even looked at.
    """
    if not isinstance(payload, dict):
        raise GenomeRejected("genome_envelope", None, "genome must be a JSON object")
    if "frozen" not in payload:
        raise GenomeRejected("frozen_key_missing", "frozen", "envelope carries no frozen block")
    validate_frozen(payload["frozen"])
    validate_genome(payload)
    return copy.deepcopy(payload)


def load_genome_file(path):
    """Load one genome envelope from a JSON file. No network, no code."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return load_genome(raw)


def load_registry(path):
    """Load a genome registry (a JSON list of envelopes). Fail closed on any.

    The registry is the engine's ONLY write target. Loading it validates every
    entry, so a single tampered genome refuses the whole registry rather than
    being silently skipped.
    """
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise GenomeRejected("genome_registry", None, "registry must be a JSON list")
    out = []
    for i, item in enumerate(raw):
        try:
            out.append(load_genome(item))
        except GenomeRejected as exc:
            raise GenomeRejected(
                exc.control, exc.key, "registry entry %d: %s" % (i, exc.detail)
            ) from exc
    return out
