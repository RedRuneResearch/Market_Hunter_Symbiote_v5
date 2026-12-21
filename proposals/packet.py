"""The proposal packet: concrete, evidenced, addressed to HEAD OF DESK.

The transparency obligation is structural, not a convention: `build_packet`
refuses to emit a proposal that has no tests behind it. A proposal with an empty
`tests` list is a bug, and the builder raises rather than shipping it.

The packet is a decision request, not a decision. It carries
`decision_required: "HEAD OF DESK"` and `auto_promote: false`, and it never
contains a signature, a key, or an order.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import desk


class ProposalError(ValueError):
    """A proposal was malformed. Refuse it, never ship it."""


def _require_tests(tests):
    if not isinstance(tests, list) or not tests:
        raise ProposalError(
            "a proposal must carry the tests it ran; an empty test list is not a proposal"
        )
    for t in tests:
        for field in ("name", "data", "settings", "result"):
            if field not in t:
                raise ProposalError("test %r missing field %r" % (t.get("name"), field))
    return True


def new_strategy_proposal(genome, scored, tests, *, generation, rationale):
    """A candidate genome that survived the veto set and ranked well."""
    _require_tests(tests)
    if scored.get("status") != "SURVIVOR":
        raise ProposalError("only a veto survivor may be proposed as a new strategy")
    composite = scored.get("composite") or {}
    return {
        "proposal_id": "P-NEW-%s" % genome["genome_id"],
        "kind": "NEW_STRATEGY",
        "headline": "New candidate strategy %s (composite %s)"
        % (genome["genome_id"], _fmt(composite.get("score"))),
        "generation": generation,
        "genome_id": genome["genome_id"],
        "genome_hash": genome["genome_hash"],
        "strategy": genome["strategy"],
        "evidence": {
            "status": scored["status"],
            "composite": composite,
            "rug_gate": scored.get("rug_gate"),
            "gates": scored.get("gates"),
            "failed_vetoes": scored.get("failed_vetoes", []),
        },
        "tests": tests,
        "rationale": rationale,
        "recommendation": "REVIEW — paper/shadow only; a human decides promotion",
    }


def parameter_adjustment_proposal(strategy_id, current, proposed, tests, *,
                                  generation, rationale, regime_id=None):
    """A concrete change to an existing desk strategy, with before/after."""
    _require_tests(tests)
    changed = {
        k: {"from": current.get(k), "to": v}
        for k, v in proposed.items()
        if current.get(k) != v
    }
    if not changed:
        raise ProposalError("no parameter actually changes; nothing to propose")
    return {
        "proposal_id": "P-ADJ-%s-%d" % (strategy_id, generation),
        "kind": "PARAMETER_ADJUST",
        "headline": "Adjust %s: %s" % (strategy_id, ", ".join(sorted(changed))),
        "generation": generation,
        "strategy_id": strategy_id,
        "regime_id": regime_id,
        "changes": changed,
        "tests": tests,
        "rationale": rationale,
        "recommendation": "REVIEW — a human decides whether to apply it",
    }


def retire_proposal(strategy_id, tests, *, generation, rationale, regime_id=None):
    """A strategy whose live outcomes diverged from its backtest."""
    _require_tests(tests)
    return {
        "proposal_id": "P-RET-%s-%d" % (strategy_id, generation),
        "kind": "RETIRE",
        "headline": "Retire or re-scope %s" % strategy_id,
        "generation": generation,
        "strategy_id": strategy_id,
        "regime_id": regime_id,
        "tests": tests,
        "rationale": rationale,
        "recommendation": "REVIEW — a human decides",
    }


def build_packet(proposals, *, generation, run_summary, learning_summary=None,
                 escalations=None):
    """Assemble the packet addressed to HEAD OF DESK.

    Refuses to emit a packet with no proposals, and refuses any proposal that
    carries no tests. The transparency obligation is enforced here, not trusted.
    """
    if not proposals:
        raise ProposalError("no proposals to send; an empty packet is not a decision request")
    for p in proposals:
        _require_tests(p.get("tests"))
    return {
        "packet_schema": "HEAD_OF_DESK_PROPOSAL/1.0.0",
        "addressed_to": "HEAD OF DESK",
        "decision_required": "HEAD OF DESK",
        "auto_promote": False,
        "funded_trading_enabled": False,
        "mode": desk.frozen_policy()["mode"],
        "generation": generation,
        "created_at": time.time(),
        "policy_digest": desk.policy_digest(),
        "run_summary": run_summary,
        "learning_summary": learning_summary or {},
        "escalations": escalations or [],
        "proposals": proposals,
        "transparency": {
            "what_was_tested": "every proposal lists its tests below",
            "on_what_data": "the walk-forward windows named in each test",
            "with_what_settings": "cost floors and window bounds in each test",
            "what_passed": "the gates that returned PASS",
            "what_failed": "the vetoes that fired, and on which genomes",
            "recommendation": "each proposal states its own recommendation",
        },
        "constraints": {
            "non_custodial": True,
            "non_executing": True,
            "no_key_material": True,
            "no_signing": True,
            "no_order_routing": True,
            "writes_to": ["genome_registry"],
        },
    }


def write_packet(path, packet):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as out:
        json.dump(packet, out, indent=2, sort_keys=True, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)
    return path


def render_packet_markdown(packet):
    """Human-readable packet for the HEAD OF DESK."""
    lines = []
    lines.append("# Proposal packet — addressed to HEAD OF DESK")
    lines.append("")
    lines.append("**Decision required:** %s · **auto_promote:** %s · **mode:** %s"
                 % (packet["decision_required"], packet["auto_promote"], packet["mode"]))
    lines.append("")
    lines.append("**Generation:** %d · **policy digest:** `%s`"
                 % (packet["generation"], packet["policy_digest"][:16]))
    lines.append("")
    lines.append("> Nothing here is deployed, funded or trading. The engine prepares "
                 "the packet; a human signs. No key, seed phrase or signing credential "
                 "exists in this package.")
    lines.append("")

    rs = packet.get("run_summary", {})
    lines.append("## Run summary")
    lines.append("")
    lines.append("| metric | value |")
    lines.append("|---|---|")
    for key in ("generation", "population_size", "survivors", "vetoed", "veto_rate",
                "seed", "lineage_path"):
        if key in rs:
            lines.append("| %s | %s |" % (key, rs[key]))
    lines.append("")

    if packet.get("escalations"):
        lines.append("## Escalations (human-owned)")
        lines.append("")
        for e in packet["escalations"]:
            lines.append("- **%s** — %s" % (e.get("gene", e.get("kind")), e.get("action", "")))
        lines.append("")

    lines.append("## Proposals")
    lines.append("")
    for p in packet["proposals"]:
        lines.append("### %s" % p["headline"])
        lines.append("")
        lines.append("- **id:** `%s` · **kind:** %s" % (p["proposal_id"], p["kind"]))
        if p.get("genome_id"):
            lines.append("- **genome:** `%s`" % p["genome_id"])
        if p.get("strategy_id"):
            lines.append("- **strategy:** `%s`" % p["strategy_id"])
        if p.get("regime_id"):
            lines.append("- **regime:** `%s`" % p["regime_id"])
        lines.append("- **rationale:** %s" % p.get("rationale", ""))
        lines.append("- **recommendation:** %s" % p.get("recommendation", ""))
        if p.get("changes"):
            lines.append("")
            lines.append("| parameter | from | to |")
            lines.append("|---|---|---|")
            for k, v in sorted(p["changes"].items()):
                lines.append("| `%s` | %s | %s |" % (k, v["from"], v["to"]))
        lines.append("")
        lines.append("**Tests run:**")
        lines.append("")
        lines.append("| test | data | settings | result |")
        lines.append("|---|---|---|---|")
        for t in p["tests"]:
            lines.append("| %s | %s | %s | %s |"
                         % (t["name"], t["data"], t["settings"], t["result"]))
        lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("_The evolution layer writes to exactly one table, the genome "
                 "registry. It cannot change a risk limit, sign a transaction, move "
                 "funds, or promote itself._")
    lines.append("")
    return "\n".join(lines)


def _fmt(x, places=4):
    if x is None:
        return "—"
    if isinstance(x, float):
        return ("%%.%df" % places) % x
    return str(x)
