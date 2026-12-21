"""Regression tests for the three defects QUANT found and fixed on 2026-11-06.

Each test is written in the direction where the engine MUST be reproducible.
Each one FAILED against the delivered package and passes against the fix.

  * D-1  `engine_entrypoint.make_evidence_source` seeded its diagnostic RNG from
         the builtin `hash()`, which is salted per process (PYTHONHASHSEED). Two
         runs of the same seed in two processes produced different veto rates and
         different best-three sets. Fixed by seeding from a stable sha256 digest.
  * D-2  `evo.lineage.replay` had no `pso` branch, so a PSO-derived genome could
         not be reconstructed from its lineage record at all. Fixed by replaying
         the same `pso_step` call the loop makes.
  * D-3  `evo.lineage.replay` started from a fresh RNG stream, so it could not
         reproduce a child that was bred after the loop's RNG had already
         consumed draws. The record now carries the RNG state captured
         immediately before the operator ran, and replay restores it.

Run:  python3 -m pytest tests/test_quant_fixes.py -v
"""
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestEvidenceSourceIsProcessStable(unittest.TestCase):
    """D-1: the same seed must give the same result in a fresh process."""

    def _run_learn(self, state_dir):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        out = subprocess.run(
            [sys.executable, "engine_entrypoint.py", "learn",
             "--generations", "1", "--population", "12", "--seed", "42",
             "--state", state_dir],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        return json.loads(out.stdout)

    def test_same_seed_same_result_across_processes(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            ra = self._run_learn(a)
            rb = self._run_learn(b)
            self.assertEqual(ra["veto_rates"], rb["veto_rates"],
                             "same seed produced different veto rates in two processes")
            self.assertEqual(ra["best_three"], rb["best_three"],
                             "same seed produced different best-three in two processes")

    def test_lineage_is_byte_identical_across_processes(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            self._run_learn(a)
            self._run_learn(b)
            la = (Path(a) / "lineage.jsonl").read_bytes()
            lb = (Path(b) / "lineage.jsonl").read_bytes()
            self.assertEqual(la, lb, "lineage.jsonl differs between two same-seed runs")


class TestLineageReplayReproducesChild(unittest.TestCase):
    """D-2 and D-3: every bred genome must be reconstructable from its record."""

    def _run_learn(self, state_dir, generations=3, population=16):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        out = subprocess.run(
            [sys.executable, "engine_entrypoint.py", "learn",
             "--generations", str(generations), "--population", str(population),
             "--seed", "42", "--state", state_dir],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=300,
        )
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        return json.loads(out.stdout)

    def test_every_bred_genome_replays_to_its_recorded_child(self):
        from evo.lineage import replay

        with tempfile.TemporaryDirectory() as d:
            self._run_learn(d)
            rows = [json.loads(l) for l in
                    (Path(d) / "lineage.jsonl").read_text().splitlines() if l.strip()]
            ckdir = Path(d) / "checkpoints"

            def resolve(parent):
                """A parent is either a gene block or a genome id (elites)."""
                if isinstance(parent, str):
                    return json.loads((ckdir / (parent + ".json")).read_text())["strategy"]
                return parent

            checked = 0
            for r in rows:
                if not r.get("operators"):
                    # An elite is carried forward unchanged and a seed genome is
                    # generated from the stream: neither is "bred", so there is
                    # no operator to replay. Only bred genomes are checked here.
                    continue
                ck = ckdir / (r["genome_id"] + ".json")
                if not ck.exists():
                    continue  # only survivors are checkpointed
                recorded = json.loads(ck.read_text())["strategy"]
                parents = [resolve(p) for p in r["parents"]]
                got = replay(r, parents)
                self.assertEqual(
                    json.dumps(got, sort_keys=True),
                    json.dumps(recorded, sort_keys=True),
                    "replay did not reproduce %s (origin=%s, ops=%s)"
                    % (r["genome_id"], r.get("origin"),
                       [o["op"] for o in r.get("operators", [])]),
                )
                checked += 1
            self.assertGreater(checked, 0, "no checkpointed genome was replayable")

    def test_pso_record_replays_deterministically(self):
        from evo import operators
        from evo.lineage import replay, record_child, _encode_state

        rng = random.Random(3)
        parent = operators.random_genome(rng)
        best = operators.random_genome(rng)
        state = rng.getstate()
        child, _v, _rec = operators.pso_step(parent, {}, parent, best, rng)

        record = record_child(
            "g-pso-test", 1, [parent, best],
            [{"op": "pso", "gene": "signal.bars", "from": 1, "to": 2}],
            seed=3, status="REJECT", origin="engine:pso",
            rng_state=_encode_state(state),
        )
        a = replay(record, [parent, best])
        b = replay(record, [parent, best])
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True),
                         "pso replay is not deterministic")
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(child, sort_keys=True),
                         "pso replay does not reproduce the recorded child")

    def test_pso_record_without_two_parents_is_refused(self):
        from evo.lineage import replay, record_child
        record = record_child(
            "g-pso-bad", 1, [], [{"op": "pso", "gene": "x", "from": 1, "to": 2}],
            seed=3, status="REJECT", origin="engine:pso",
        )
        with self.assertRaises(ValueError):
            replay(record, [])


if __name__ == "__main__":
    unittest.main()
