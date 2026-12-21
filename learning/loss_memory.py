"""Loss memory: what failed, why, and what it looked like.

The engine keeps a record of every genome that was vetoed, keyed by a
structural signature (the gene slots) and the veto that killed it. Before a new
generation proposes a shape, it can ask: has this shape already failed for this
reason? If so, the shape is deprioritised rather than re-proposed.

This is the difference between "restart each time" and "learn from failure".
The memory is persisted as JSON and reloaded at the start of the next run.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def structural_signature(spec):
    """The gene slots only: which signal, filter, sizing, exit."""
    return "|".join(str(spec.get(slot)) for slot in ("signal", "filter", "sizing", "exit"))


def _atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)


class LossMemory:
    """Persistent record of failed genomes and the reasons they failed."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = {"schema": "loss_memory/1", "failures": {}, "by_veto": {},
                     "by_regime": {}, "generations": 0}
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))

    def record(self, spec, failed_vetoes, generation, score=None, *, regime_key=None):
        """Record one failed genome. Keyed by structural signature + veto (+ optional regime)."""
        sig = structural_signature(spec)
        if regime_key is not None:
            rkey = str(regime_key)
            rb = self.data.setdefault("by_regime", {}).setdefault(rkey, {})
            fam = str(spec.get("signal", sig))
            rf = rb.setdefault(fam, {"count": 0, "vetoes": {}, "last_generation": 0})
            rf["count"] += 1
            rf["last_generation"] = generation
            for veto in failed_vetoes:
                rf["vetoes"][veto] = rf["vetoes"].get(veto, 0) + 1
        entry = self.data["failures"].setdefault(
            sig, {"signature": sig, "count": 0, "vetoes": {}, "last_generation": 0,
                  "best_score": None}
        )
        entry["count"] += 1
        entry["last_generation"] = generation
        for veto in failed_vetoes:
            entry["vetoes"][veto] = entry["vetoes"].get(veto, 0) + 1
            self.data["by_veto"][veto] = self.data["by_veto"].get(veto, 0) + 1
        if score is not None:
            if entry["best_score"] is None or score > entry["best_score"]:
                entry["best_score"] = score

    def record_survivor(self, spec, generation, score):
        """A survivor is evidence the shape is viable; clear its failure count."""
        sig = structural_signature(spec)
        entry = self.data["failures"].get(sig)
        if entry is not None:
            entry["survived_generation"] = generation
            entry["survivor_score"] = score

    def is_known_dead(self, spec, veto, threshold=3):
        """Has this shape already failed for this reason at least `threshold` times?"""
        entry = self.data["failures"].get(structural_signature(spec))
        if entry is None:
            return False
        return entry["vetoes"].get(veto, 0) >= threshold

    def dead_shapes(self, threshold=3):
        """Shapes that have failed repeatedly, with the veto that killed them."""
        out = []
        for sig, entry in self.data["failures"].items():
            for veto, count in entry["vetoes"].items():
                if count >= threshold:
                    out.append({"signature": sig, "veto": veto, "count": count})
        return sorted(out, key=lambda x: -x["count"])

    def top_vetoes(self, n=5):
        return sorted(self.data["by_veto"].items(), key=lambda kv: -kv[1])[:n]

    def save(self):
        _atomic_json(self.path, self.data)

    def summary(self):
        return {
            "distinct_failed_shapes": len(self.data["failures"]),
            "total_failures": sum(e["count"] for e in self.data["failures"].values()),
            "top_vetoes": self.top_vetoes(),
            "dead_shapes": len(self.dead_shapes()),
        }
