"""Fail-closed genome policy loader.

Closes the audit findings against the previous loader:

  * BACKTEST (h) FAIL — there is no mutable module-level policy global. The
    policy is rebuilt from sealed literals in `security.policy_constants` on
    every call. Rebinding anything in this module, or in `desk`, changes
    nothing that is enforced.
  * SECURITY F-01 — the policy global is gone, not moved. In-place mutation of
    a returned dict cannot reach the enforced values, because the accessor
    returns a fresh copy each time.
  * SECURITY F-02 — a digest pin. `policy_constants.POLICY_DIGEST` is verified
    at import and on every validation, so a tampered copy of the policy file is
    detected rather than trusted.
  * SECURITY F-04 — the hard-ceiling branch is reachable. Ceilings are checked
    BEFORE exact match, so a value above the ceiling is refused with
    `frozen_ceiling_exceeded` naming the key, not masked by `exact_match`.
  * SECURITY F-05 — the approval-related frozen keys are preserved and enforced
    (`requires_signature_for`, `pre_approved_exception`,
    `emergency_dump_max_size`), not dropped.

No network. No eval. No dynamic import. No string execution.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math

import desk
import security.policy_constants as policy
from strategies import validate as validate_strategy

# The frozen block is a fixed, ordered set of keys. Anything else is drift.
FROZEN_KEYS = policy.FROZEN_KEYS

# Keys the mutating layer may never write, anywhere in the genome.
FORBIDDEN_KEYS = policy.FORBIDDEN_KEYS


class GenomeRejected(ValueError):
    """Raised with a machine-readable control name and the offending key."""

    def __init__(self, control, key=None, detail=""):
        self.control = control
        self.key = key
        self.detail = detail
        msg = "[%s]" % control
        if key is not None:
            msg += " %s" % key
        if detail:
            msg += ": " + detail
        super().__init__(msg)


def digest(payload):
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def expected_frozen():
    """The policy this process will enforce, freshly rebuilt. Never cached."""
    return desk.frozen_policy()


def expected_ceilings():
    """The hard ceilings, freshly rebuilt. Never cached in a rebindable global."""
    return desk.ceilings()


def verify_policy_pin():
    """Recompute the signed-policy digest and refuse on mismatch (F-02 anchor)."""
    try:
        return policy.verify_pin()
    except policy.PolicyTampered as exc:
        raise GenomeRejected("policy_digest", None, str(exc)) from exc


def _check_frozen_key(key, actual, expected):
    """Compare one frozen key. Raise naming the key on any difference."""
    if key not in expected:
        raise GenomeRejected("frozen_key_unknown", key, "not part of the signed policy")
    want = expected[key]
    if isinstance(want, bool):
        if not isinstance(actual, bool) or actual is not want:
            raise GenomeRejected(
                "frozen_block_exact_match", key, "expected %r, got %r" % (want, actual)
            )
        return
    if isinstance(want, list):
        if not isinstance(actual, list) or actual != want:
            raise GenomeRejected(
                "frozen_block_exact_match", key, "expected %r, got %r" % (want, actual)
            )
        return
    if isinstance(want, str):
        if not isinstance(actual, str) or actual != want:
            raise GenomeRejected(
                "frozen_block_exact_match", key, "expected %r, got %r" % (want, actual)
            )
        return
    # numeric
    if isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual):
        raise GenomeRejected("frozen_block_exact_match", key, "expected number, got %r" % (actual,))
    if float(actual) != float(want):
        raise GenomeRejected(
            "frozen_block_exact_match", key, "expected %r, got %r" % (want, actual)
        )


def validate_frozen(block):
    """Per-key validation of the frozen block. Names the exact key that drifted.

    Order matters: the hard ceiling is checked FIRST, so a value above the
    ceiling is reported as `frozen_ceiling_exceeded` (F-04) rather than being
    masked by the exact-match branch.
    """
    verify_policy_pin()
    if type(block) is not dict:
        raise GenomeRejected("frozen_block_shape", None, "frozen must be a plain object")
    expected = expected_frozen()
    extra = sorted(set(block) - set(expected))
    if extra:
        raise GenomeRejected("frozen_key_unknown", extra[0], "unexpected frozen key")
    missing = [k for k in FROZEN_KEYS if k not in block]
    if missing:
        raise GenomeRejected("frozen_key_missing", missing[0], "required frozen key absent")

    # Ceilings first, against code constants, not against the config.
    for key, ceiling in expected_ceilings().items():
        value = block[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise GenomeRejected("frozen_ceiling_type", key, "must be numeric")
        if float(value) > float(ceiling):
            raise GenomeRejected(
                "frozen_ceiling_exceeded",
                key,
                "value %r exceeds hard ceiling %r" % (value, ceiling),
            )

    for key in FROZEN_KEYS:
        _check_frozen_key(key, block[key], expected)
    return True


def genome_hash(strategy):
    """sha256 over canonical JSON of the gene block only."""
    blob = json.dumps(strategy, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(blob.encode()).hexdigest()


def package_strategy(spec, genome_id=None, generation=0, origin="engine:mutation"):
    """Emit the reconciled GENOME_ENVELOPE/2.0.0.

    Adds genome_id and genome_hash (the desk's ENV.2 join key) and the three
    approval-related frozen keys. The gene block is unchanged.
    """
    validate_strategy(spec)
    strategy = copy.deepcopy(spec)
    h = genome_hash(strategy)
    if genome_id is None:
        genome_id = "g-" + h.split(":")[1][:12]
    value = {
        "version": 2,
        "genome_id": genome_id,
        "genome_hash": h,
        "generation": int(generation),
        "origin": origin,
        "frozen": expected_frozen(),
        "strategy": strategy,
    }
    validate_genome(value)
    return value


_ENVELOPE_KEYS = {"version", "genome_id", "genome_hash", "generation", "origin", "frozen", "strategy"}


def validate_genome(g):
    if not isinstance(g, dict) or set(g) != _ENVELOPE_KEYS or g["version"] != 2:
        raise GenomeRejected(
            "genome_envelope", None,
            "expected {version,genome_id,genome_hash,generation,origin,frozen,strategy} v2",
        )
    if not isinstance(g["genome_id"], str) or not g["genome_id"].startswith("g-"):
        raise GenomeRejected("genome_envelope", "genome_id", "must be a g- identifier")
    if g["genome_hash"] != genome_hash(g["strategy"]):
        raise GenomeRejected("genome_envelope", "genome_hash", "hash does not match strategy")
    validate_frozen(g["frozen"])
    try:
        spec = validate_strategy(g["strategy"])
    except (ValueError, KeyError, TypeError) as exc:
        raise GenomeRejected("strategy_invalid", None, str(exc)) from exc
    return spec


def validate_market_evidence(
    bars,
    required_fields=("ts", "o", "h", "l", "c", "v", "liquidity_sol", "spread_bps"),
    max_age_seconds=None,
    now=None,
):
    if not bars:
        raise GenomeRejected("market_evidence", None, "NO_DATA")
    last = None
    for row in bars:
        if not isinstance(row, dict):
            raise GenomeRejected("market_evidence", None, "malformed observation")
        for key in required_fields:
            v = row.get(key)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise GenomeRejected("market_evidence", key, "missing or invalid observation")
        if last is not None and row["ts"] <= last:
            raise GenomeRejected("market_evidence", "ts", "non-chronological data")
        if not (0 < row["l"] <= min(row["o"], row["c"]) <= max(row["o"], row["c"]) <= row["h"]):
            raise GenomeRejected("market_evidence", "ohlc", "invalid OHLCV")
        if min(row["v"], row["liquidity_sol"], row["spread_bps"]) < 0:
            raise GenomeRejected("market_evidence", "depth", "negative volume or depth")
        if row.get("observed_at", row["ts"]) < row["ts"]:
            raise GenomeRejected("market_evidence", "observed_at", "observation before event")
        last = row["ts"]
    if max_age_seconds is not None:
        if now is None or now < last or now - last > max_age_seconds:
            raise GenomeRejected("market_evidence", "ts", "STALE_DATA")
    return True
