"""Curriculum: the search-space adjustments the engine derives from its failures.

This is the mechanism that turns a high veto rate into a better search rather
than a longer one. It reads the loss memory and the environment memory and
produces concrete, bounded adjustments:

  * which structural shapes are dead and should be deprioritised,
  * which gene regions are being pressed against a bound (a sign the bound is
    binding, which is reported to the human — never widened by the engine),
  * which operators are productive (produced survivors) and should get more of
    the population budget.

The curriculum NEVER widens a bound. A bound that is being pressed is an
escalation to the human, not an adjustment the engine may make.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from strategies import RULES, SLOTS, required_params


def _atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)


class Curriculum:
    """Derives bounded search adjustments from the engine's own failures."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = {
            "schema": "curriculum/1",
            "generations_seen": 0,
            "operator_yield": {},
            "pressed_bounds": {},
            "deprioritised_shapes": [],
            "escalations": [],
        }
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))

    def observe(self, generation, results, lineage_records):
        """Update the curriculum from one generation's results and lineage."""
        self.data["generations_seen"] = max(self.data["generations_seen"], generation)
        by_id = {r["genome_id"]: r for r in results}
        for rec in lineage_records:
            ops = rec.get("operators", [])
            if not ops:
                continue
            op = ops[0].get("op", "seed")
            bucket = self.data["operator_yield"].setdefault(
                op, {"attempts": 0, "survivors": 0}
            )
            bucket["attempts"] += 1
            if by_id.get(rec["genome_id"], {}).get("status") == "SURVIVOR":
                bucket["survivors"] += 1

        # Which bounds are being pressed? A gene sitting on its edge is a signal
        # for the human, never a licence for the engine to widen it.
        for r in results:
            spec = r.get("spec")
            if not isinstance(spec, dict):
                continue
            for name, (lo, hi) in required_params(spec).items():
                value = spec["params"][name]
                width = hi - lo
                if width <= 0:
                    continue
                if min(value - lo, hi - value) <= 0.02 * width:
                    entry = self.data["pressed_bounds"].setdefault(
                        name, {"count": 0, "lo": lo, "hi": hi, "last_generation": 0}
                    )
                    entry["count"] += 1
                    entry["last_generation"] = generation

    def deprioritise(self, dead_shapes):
        """Record shapes the loss memory has proven dead."""
        self.data["deprioritised_shapes"] = [
            {"signature": d["signature"], "veto": d["veto"], "count": d["count"]}
            for d in dead_shapes
        ]

    def escalations(self):
        """Bounds pressed hard enough that the human should look at them.

        The engine does NOT widen a bound. It reports the pressure and stops.
        """
        out = []
        for name, entry in self.data["pressed_bounds"].items():
            if entry["count"] >= 5:
                out.append(
                    {
                        "gene": name,
                        "pressed_count": entry["count"],
                        "current_bounds": [entry["lo"], entry["hi"]],
                        "action": "ESCALATE — the engine may not widen a bound",
                    }
                )
        self.data["escalations"] = out
        return out

    def operator_weights(self):
        """Population budget weights by operator, from observed survivor yield."""
        out = {}
        for op, bucket in self.data["operator_yield"].items():
            attempts = bucket["attempts"]
            if attempts == 0:
                continue
            out[op] = bucket["survivors"] / attempts
        return out

    def save(self):
        _atomic_json(self.path, self.data)

    def summary(self):
        return {
            "generations_seen": self.data["generations_seen"],
            "operator_yield": self.data["operator_yield"],
            "pressed_bounds": len(self.data["pressed_bounds"]),
            "deprioritised_shapes": len(self.data["deprioritised_shapes"]),
            "escalations": len(self.escalations()),
        }
