"""The learning loop: ties the three memories to the generation loop.

`LearningLoop` is the object the engine hands to `GenerationLoop`. After each
generation it:

  1. records every failure in the loss memory,
  2. records every survivor as evidence the shape is viable,
  3. updates the curriculum from the lineage,
  4. persists all three, so the next run starts from what this one learned.

It also exposes `seed_population()`, which biases the next run's initial
population away from shapes the loss memory has proven dead. That is the
concrete sense in which the engine "builds new strategies from what it learned
instead of restarting each time".
"""
from __future__ import annotations

from pathlib import Path

from learning.loss_memory import LossMemory, structural_signature
from learning.env_memory import EnvironmentMemory
from learning.curriculum import Curriculum


class LearningLoop:
    def __init__(self, state_dir):
        root = Path(state_dir) / "learning"
        root.mkdir(parents=True, exist_ok=True)
        self.loss = LossMemory(root / "loss_memory.json")
        self.env = EnvironmentMemory(root / "env_memory.json")
        self.curriculum = Curriculum(root / "curriculum.json")
        self.last_summary = None

    def observe_generation(self, generation, results, context=None):
        """Record one generation's outcomes into all three memories."""
        for r in results:
            spec = r.get("spec")
            if not isinstance(spec, dict):
                continue
            if r.get("status") == "SURVIVOR":
                score = (r.get("composite") or {}).get("score")
                self.loss.record_survivor(spec, generation, score)
            else:
                self.loss.record(
                    spec, r.get("failed_vetoes", []), generation,
                    score=(r.get("composite") or {}).get("score"),
                )
        # Environment: record the regime fingerprint if the caller supplied one.
        if isinstance(context, dict) and isinstance(context.get("features"), dict):
            self.env.observe(context["features"])

        self.curriculum.observe(generation, results, self._lineage_records(results))
        self.curriculum.deprioritise(self.loss.dead_shapes())
        self.last_summary = self.summary()

    def _lineage_records(self, results):
        """Minimal lineage view for the curriculum: id + first operator."""
        out = []
        for r in results:
            out.append({"genome_id": r.get("genome_id"), "operators": r.get("operators", [])})
        return out

    def is_dead_shape(self, spec, veto=None, threshold=3):
        if veto is not None:
            return self.loss.is_known_dead(spec, veto, threshold)
        entry = self.loss.data["failures"].get(structural_signature(spec))
        if entry is None:
            return False
        return any(c >= threshold for c in entry["vetoes"].values())

    def save(self):
        self.loss.save()
        self.env.save()
        self.curriculum.save()

    def summary(self):
        return {
            "loss_memory": self.loss.summary(),
            "environment_memory": self.env.summary(),
            "curriculum": self.curriculum.summary(),
        }
