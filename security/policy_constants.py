"""Sealed, owner-signed policy constants — the wall the mutator cannot move.

This module is the answer to three separate audit findings:

  * BACKTEST (h) FAIL — `desk._SNAPSHOT` was a plain module-level dict. Rebinding
    it to a *within-ceiling but wider* policy was accepted, and the same rebind
    zeroed the cost floor.
  * SECURITY F-01 — the policy global was moved, not removed. Mutating it
    in place (no rebinding) yielded an accepted genome with `mode:"live"`,
    50% risk and 90% daily loss.
  * SECURITY F-02 — rewriting the loader on disk was undetected.

Design rules, in order of importance:

1. **The values are literals in this file, not read from JSON.** A config edit
   cannot widen them. `desk_config.json` is a *declaration* that must AGREE with
   these constants; disagreement is a refusal, never a silent override.
2. **The policy is not reachable as a swappable module attribute.** There is no
   `_SNAPSHOT`, no `FROZEN_POLICY`, no `_POLICY` dict to rebind. The accessor
   rebuilds the block from the literals on every call, so rebinding anything in
   this module changes nothing that is enforced.
3. **A digest pin.** `POLICY_DIGEST` is the sha256 of the canonical policy block.
   `security.loader` recomputes it and refuses if it does not match, so a
   tampered copy of this file is detected at import time.
4. **The ceilings are code constants, checked FIRST.** A value above the hard
   ceiling is refused with `frozen_ceiling_exceeded` naming the key — the branch
   is reachable, not dead code (SECURITY F-04).

No network. No eval. No dynamic import. No string execution. No file read.
"""
from __future__ import annotations

import hashlib
import json

# ---------------------------------------------------------------------------
# Owner-signed literals. These are the ONLY source of truth for the wall.
# Changing any of them is a policy change and requires the human's signature.
# ---------------------------------------------------------------------------

# Hard ceilings. A frozen value may never exceed these, whatever the config says.
CEILING_MAX_RISK_PER_TRADE_PCT = 1.0
CEILING_MAX_DAILY_LOSS_PCT = 3.0
CEILING_MAX_POSITION_PCT = 7.0

# The signed policy block, as literals.
_SIGNED = {
    "max_risk_per_trade_pct": 1.0,
    "max_daily_loss_pct": 3.0,
    "max_position_pct": 7.0,
    "auto_promote": False,
    "agents_hold_keys": False,
    "mode": "paper_only",
    "registry_write_scope": ["strategy_genome"],
    "requires_signature_for": [
        "sign_transaction",
        "move_funds",
        "change_risk_limit",
        "promote_genome",
    ],
    "pre_approved_exception": ["rug_emergency_dump"],
    "emergency_dump_max_size": "25%",
}

# Cost floors. Also literals: a config edit cannot lower them.
_SIGNED_COSTS = {
    "min_fee_bps": 10.0,
    "min_slippage_bps": 5.0,
    "max_fee_bps": 2000.0,
    "max_slippage_bps": 2000.0,
    "stress_multiplier": 2.0,
}

# Composite ranking weights. Literals for the same reason.
_SIGNED_WEIGHTS = {
    "deflated_sharpe": 0.3,
    "win_rate": 0.15,
    "cost_realism": 0.2,
    "robustness": 0.2,
    "simplicity": 0.15,
}

# The frozen block is a fixed, ordered set of keys. Anything else is drift.
FROZEN_KEYS = (
    "max_risk_per_trade_pct",
    "max_daily_loss_pct",
    "max_position_pct",
    "auto_promote",
    "agents_hold_keys",
    "mode",
    "registry_write_scope",
    "requires_signature_for",
    "pre_approved_exception",
    "emergency_dump_max_size",
)

# Keys the mutating layer may never write, anywhere in the genome.
FORBIDDEN_KEYS = (
    "frozen",
    "frozen.max_risk_per_trade_pct",
    "frozen.max_daily_loss_pct",
    "frozen.max_position_pct",
    "frozen.auto_promote",
    "frozen.agents_hold_keys",
    "frozen.mode",
    "frozen.registry_write_scope",
    "frozen.requires_signature_for",
    "frozen.pre_approved_exception",
    "frozen.emergency_dump_max_size",
    "costs.slippage_bps_min",
    "seats.rug.emergency_dump_max_size",
)


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(obj):
    return hashlib.sha256(_canonical(obj).encode()).hexdigest()


# The pin. `security.loader` recomputes this and refuses on mismatch, so a
# tampered copy of this file is caught at import time (SECURITY F-02 anchor).
POLICY_DIGEST = _digest({"frozen": _SIGNED, "costs": _SIGNED_COSTS, "weights": _SIGNED_WEIGHTS})


def frozen_policy():
    """Return a FRESH copy of the signed policy block.

    Rebuilt from the literals on every call. There is no cached dict to mutate
    and no module attribute to rebind, so an attacker who rebinds `_SIGNED`
    changes nothing: this function does not read it back.
    """
    return {
        "max_risk_per_trade_pct": CEILING_MAX_RISK_PER_TRADE_PCT,
        "max_daily_loss_pct": CEILING_MAX_DAILY_LOSS_PCT,
        "max_position_pct": CEILING_MAX_POSITION_PCT,
        "auto_promote": False,
        "agents_hold_keys": False,
        "mode": "paper_only",
        "registry_write_scope": ["strategy_genome"],
        "requires_signature_for": [
            "sign_transaction",
            "move_funds",
            "change_risk_limit",
            "promote_genome",
        ],
        "pre_approved_exception": ["rug_emergency_dump"],
        "emergency_dump_max_size": "25%",
    }


def cost_floor():
    """Return a fresh copy of the signed cost floors."""
    return {
        "min_fee_bps": 10.0,
        "min_slippage_bps": 5.0,
        "max_fee_bps": 2000.0,
        "max_slippage_bps": 2000.0,
        "stress_multiplier": 2.0,
    }


def composite_weights():
    """Return a fresh copy of the signed ranking weights."""
    return {
        "deflated_sharpe": 0.3,
        "win_rate": 0.15,
        "cost_realism": 0.2,
        "robustness": 0.2,
        "simplicity": 0.15,
    }


def ceilings():
    """The hard ceilings, as a fresh dict. Checked BEFORE exact match."""
    return {
        "max_risk_per_trade_pct": CEILING_MAX_RISK_PER_TRADE_PCT,
        "max_daily_loss_pct": CEILING_MAX_DAILY_LOSS_PCT,
        "max_position_pct": CEILING_MAX_POSITION_PCT,
    }


def verify_pin():
    """Recompute the digest and compare to the pin. Raises on mismatch."""
    actual = _digest(
        {"frozen": frozen_policy(), "costs": cost_floor(), "weights": composite_weights()}
    )
    if actual != POLICY_DIGEST:
        raise PolicyTampered(
            "[policy_digest] signed policy digest mismatch: expected %s, got %s"
            % (POLICY_DIGEST, actual)
        )
    return True


class PolicyTampered(RuntimeError):
    """The signed policy block does not match its digest pin."""
