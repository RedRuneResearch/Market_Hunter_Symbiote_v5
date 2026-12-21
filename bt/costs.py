"""Cost realism: the floor a genome must clear before it is ever scored.

Defect (a) repair. The original engine accepted fee_bps=0 and slippage_bps=0
because it only checked `cost >= 0`. A zero-cost backtest is not a conservative
backtest, it is a different, easier world. This module refuses any evaluation
whose assumed costs fall below the owner-set floor in desk_config.json.

The floor is read from desk.py on every call, so a caller cannot cache a
permissive value, and it is never a module-level mutable global.
"""
from __future__ import annotations

import math

import desk


class CostFloorBreach(ValueError):
    """Raised with the exact field and the floor it violated."""

    def __init__(self, field, value, floor, detail=""):
        self.field = field
        self.value = value
        self.floor = floor
        self.detail = detail
        msg = "[cost_floor] %s=%r below floor %r" % (field, value, floor)
        if detail:
            msg += ": " + detail
        super().__init__(msg)


def _number(name, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise CostFloorBreach(name, value, None, "must be a finite number")
    return float(value)


def check_costs(fee_bps, slippage_bps):
    """Refuse any cost assumption below the configured floor. Returns the pair."""
    floor = desk.cost_floor()
    fee = _number("fee_bps", fee_bps)
    slip = _number("slippage_bps", slippage_bps)

    if fee < floor["min_fee_bps"]:
        raise CostFloorBreach("fee_bps", fee, floor["min_fee_bps"])
    if slip < floor["min_slippage_bps"]:
        raise CostFloorBreach("slippage_bps", slip, floor["min_slippage_bps"])
    if fee > floor["max_fee_bps"]:
        raise CostFloorBreach("fee_bps", fee, floor["max_fee_bps"], "above sanity ceiling")
    if slip > floor["max_slippage_bps"]:
        raise CostFloorBreach("slippage_bps", slip, floor["max_slippage_bps"], "above sanity ceiling")
    return fee, slip


def stressed(fee_bps, slippage_bps, multiplier=None):
    """Apply the configured stress multiplier, re-checking the floor afterwards."""
    floor = desk.cost_floor()
    m = floor["stress_multiplier"] if multiplier is None else float(multiplier)
    if m < 1.0:
        raise CostFloorBreach("stress_multiplier", m, 1.0, "stress may only increase costs")
    fee, slip = check_costs(fee_bps, slippage_bps)
    return check_costs(fee * m, slip * m)


def cost_realism_score(fee_bps, slippage_bps, observed_spread_bps=None):
    """0..1 term for the composite. Higher means the assumption is more honest.

    A genome that only survives at the floor is not rewarded; a genome that
    survives at a realistic cost above the floor scores higher. This is a
    ranking term, never a veto.
    """
    floor = desk.cost_floor()
    fee, slip = check_costs(fee_bps, slippage_bps)
    total = fee + slip
    floor_total = floor["min_fee_bps"] + floor["min_slippage_bps"]
    if total <= 0:
        return 0.0
    # Ratio of assumed cost to the floor, capped at 1.0 at 3x the floor.
    ratio = min(1.0, (total - floor_total) / (2.0 * floor_total)) if floor_total else 0.0
    if observed_spread_bps is not None:
        try:
            spread = float(observed_spread_bps)
        except (TypeError, ValueError):
            spread = 0.0
        # Penalise assumptions that ignore a wide observed spread.
        if spread > 0 and slip < spread / 2.0:
            ratio *= 0.5
    return max(0.0, min(1.0, ratio))
