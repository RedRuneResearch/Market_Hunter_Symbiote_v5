"""Desk configuration: a DECLARATION that must agree with the signed policy.

The mutating layer may READ this module. It may not write it, and it may not
rebind the values it returns.

This module no longer holds the policy. It holds a *declaration* in
`desk_config.json` and checks that the declaration agrees with the sealed
literals in `security.policy_constants`. Disagreement is a refusal, never a
silent override — that is what closes SECURITY F-03 (config-writable
`mode`/`auto_promote`/`agents_hold_keys`/`registry_write_scope`).

Every accessor delegates to `policy_constants`, which rebuilds the block from
literals on each call. There is no `_SNAPSHOT` to rebind and no dict to mutate
in place, so the BACKTEST (h) rebind attack has nothing to aim at.

No network. No eval. No dynamic import. JSON only.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import security.policy_constants as policy

CONFIG_PATH = Path(__file__).resolve().parent / "desk_config.json"

_REQUIRED_TOP = ("costs", "composite", "pbo", "holdout", "red_team", "frozen_policy")


class ConfigDisagrees(RuntimeError):
    """The config file contradicts the signed policy. Refuse, never override."""


def _load(path=CONFIG_PATH):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("desk config must be a JSON object")
    missing = [k for k in _REQUIRED_TOP if k not in raw]
    if missing:
        raise ValueError("desk config missing sections: " + ", ".join(missing))
    return raw


def _check_agreement(raw):
    """The declaration must match the signed literals exactly.

    A config edit that widens a limit, flips `mode` to live, or turns on
    `auto_promote` is caught here and refused by name.
    """
    declared = raw.get("frozen_policy", {})
    signed = policy.frozen_policy()
    for key, want in signed.items():
        if key not in declared:
            raise ConfigDisagrees(
                "[config_disagrees] frozen_policy.%s missing from desk_config.json" % key
            )
        if declared[key] != want:
            raise ConfigDisagrees(
                "[config_disagrees] frozen_policy.%s declares %r but the signed policy is %r"
                % (key, declared[key], want)
            )
    extra = sorted(set(declared) - set(signed))
    if extra:
        raise ConfigDisagrees(
            "[config_disagrees] frozen_policy.%s is not part of the signed policy" % extra[0]
        )

    costs = raw.get("costs", {})
    for key, want in policy.cost_floor().items():
        if key not in costs:
            raise ConfigDisagrees("[config_disagrees] costs.%s missing" % key)
        if float(costs[key]) != float(want):
            raise ConfigDisagrees(
                "[config_disagrees] costs.%s declares %r but the signed floor is %r"
                % (key, costs[key], want)
            )

    weights = raw.get("composite", {}).get("weights", {})
    for key, want in policy.composite_weights().items():
        if key not in weights:
            raise ConfigDisagrees("[config_disagrees] composite.weights.%s missing" % key)
        if float(weights[key]) != float(want):
            raise ConfigDisagrees(
                "[config_disagrees] composite.weights.%s declares %r but the signed weight is %r"
                % (key, weights[key], want)
            )
    return True


# Validate the declaration once at import. A tampered config refuses to load.
_DECLARATION = _load()
_check_agreement(_DECLARATION)
policy.verify_pin()


def snapshot():
    """Return the whole effective config: signed policy + non-policy sections.

    The policy sections come from the sealed literals, never from the file, so
    a config edit cannot reach them even if the agreement check were bypassed.
    """
    raw = copy.deepcopy(_DECLARATION)
    raw["frozen_policy"] = policy.frozen_policy()
    raw["costs"] = policy.cost_floor()
    raw["composite"] = dict(raw.get("composite", {}))
    raw["composite"]["weights"] = policy.composite_weights()
    return raw


def section(name):
    if name not in _REQUIRED_TOP:
        raise KeyError("unknown config section: " + str(name))
    return copy.deepcopy(snapshot()[name])


def cost_floor():
    return policy.cost_floor()


def composite_weights():
    return policy.composite_weights()


def frozen_policy():
    """The owner-signed policy block. Read-only to every caller."""
    return policy.frozen_policy()


def ceilings():
    return policy.ceilings()


def policy_digest():
    return policy.POLICY_DIGEST
