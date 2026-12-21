"""Defect (f): package completeness and layout.

The published set must import and run one genome end to end from a CLEAN
EXTRACTION, with no repair step. This test builds the distribution archive,
extracts it into a fresh temporary directory, and runs the engine there as a
subprocess with an empty PYTHONPATH.

It also proves the vault archive is self-contained: every module the restored
snapshot needs is inside it, including memory.py and the package __init__ files.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Every module the engine imports at runtime. If one is missing from the
# published set, a clean extraction cannot import.
REQUIRED_MODULES = [
    "desk",
    "strategies",
    "security.loader",
    "bt.costs",
    "bt.composite",
    "bt.verdict",
    "bt.gates",
    "bt.overfit",
    "bt.runner",
    "memory",
    "hybrid",
    "engine",
    "symbiote",
    "shadow",
    "data.jupiter",
    "data.birdeye",
    "data.quality",
    "genetic_algorithm_reviewed",
    "genetic_algorithm_evolutionary_memory",
    "market_regime_adaptation",
]

REQUIRED_FILES = [
    "desk.py",
    "desk_config.json",
    "memory.py",
    "bt/__init__.py",
    "bt/costs.py",
    "bt/composite.py",
    "security/__init__.py",
    "data/__init__.py",
]


def build_archive(dest):
    """Package the published set exactly as the distribution does."""
    skip_dirs = {"__pycache__", ".pytest_cache", "state", "originals", ".git"}
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(ROOT.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(ROOT)
            if any(part in skip_dirs for part in rel.parts):
                continue
            if rel.suffix in (".pyc", ".pyo"):
                continue
            z.write(path, str(Path("genetic_algo") / rel))
    return dest


class TestPackageCompleteness(unittest.TestCase):
    def test_required_files_present(self):
        for rel in REQUIRED_FILES:
            self.assertTrue((ROOT / rel).is_file(), "missing published module: " + rel)

    def test_all_modules_import(self):
        import importlib

        for name in REQUIRED_MODULES:
            with self.subTest(module=name):
                importlib.import_module(name)

    def test_clean_extraction_imports_and_runs(self):
        with tempfile.TemporaryDirectory() as d:
            archive = Path(d) / "genetic_algo.zip"
            build_archive(archive)
            extract = Path(d) / "extract"
            extract.mkdir()
            with zipfile.ZipFile(archive) as z:
                z.extractall(extract)
            pkg = extract / "genetic_algo"
            self.assertTrue((pkg / "engine.py").is_file())

            env = dict(os.environ)
            env.pop("PYTHONPATH", None)
            env["PYTHONDONTWRITEBYTECODE"] = "1"

            # 1. Every module imports from the clean tree.
            code = (
                "import importlib,sys;"
                "mods=%r;"
                "[importlib.import_module(m) for m in mods];"
                "print('IMPORTS_OK')" % (REQUIRED_MODULES,)
            )
            r = subprocess.run([sys.executable, "-c", code], cwd=str(pkg), env=env,
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("IMPORTS_OK", r.stdout)

            # 2. One genome runs end to end: status, then a research run.
            r = subprocess.run([sys.executable, "engine.py", "status"], cwd=str(pkg),
                               env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)["mode"], "PAPER_ONLY")

            bars = Path(d) / "bars.jsonl"
            rows = []
            for i in range(400):
                rows.append(json.dumps({
                    "ts": 1700000000 + i * 3600, "o": 1.0, "h": 1.05, "l": 0.95,
                    "c": 1.0, "v": 1000.0, "liquidity_sol": 20000.0, "spread_bps": 10.0,
                }))
            bars.write_text("\n".join(rows) + "\n")

            r = subprocess.run(
                [sys.executable, "engine.py", "research", "--bars", str(bars),
                 "--source", "synthetic_diagnostic", "--fee-bps", "30",
                 "--slippage-bps", "30", "--population", "6", "--generations", "1",
                 "--seed", "13", "--state", str(Path(d) / "state")],
                cwd=str(pkg), env=env, capture_output=True, text=True, timeout=300,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)
            self.assertIn(out["status"],
                          ("NO_VALIDATED_CANDIDATE", "INCOMPLETE", "REJECT"))
            self.assertEqual(out["holdout"], "UNSPENT")
            self.assertFalse(out["promoted"])

    def test_vault_archive_is_self_contained(self):
        from symbiote import SymbioteVault, FILES
        from security.loader import package_strategy
        from strategies import required_params

        x = {"signal": "bounce", "filter": "none", "sizing": "fixed", "exit": "fixed", "params": {}}
        x["params"] = {k: (a + b) / 2 for k, (a, b) in required_params(x).items()}
        with tempfile.TemporaryDirectory() as d:
            v = SymbioteVault(d)
            rev = v.checkpoint({"status": "RESEARCH_ELIGIBLE",
                                "genome": package_strategy(x), "gates": {"all": True}})
            with zipfile.ZipFile(Path(d) / (rev + ".zip")) as z:
                names = set(z.namelist())
            for needed in ("source/memory.py", "source/bt/__init__.py",
                           "source/security/__init__.py", "source/desk_config.json"):
                self.assertIn(needed, names, "vault archive missing " + needed)
            self.assertEqual(len(FILES), len(set(FILES)))


class TestDeterminism(unittest.TestCase):
    def test_same_seed_same_offspring(self):
        from hybrid import FitnessContext, run_hybrid
        from strategies import required_params

        def stub(strategy, data, start, end, fee_bps, slippage_bps):
            eps = [{"day": int(data[start]["ts"] // 86400) + i, "net_return": 0.004}
                   for i in range(35)]
            return {"net_return": 0.18, "max_drawdown": 0.05, "trade_count": 110,
                    "rug_exposure": 0, "win_rate": 0.65, "bars_evaluated": end - start,
                    "episodes": eps, "source": "TEST_STUB"}

        data = [{"ts": 1700000000 + i * 3600, "o": 1.0, "h": 1.05, "l": 0.95,
                 "c": 1.0, "v": 1000.0, "liquidity_sol": 20000.0, "spread_bps": 10.0}
                for i in range(400)]
        runs = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as d:
                ctx = FitnessContext(stub, data, 220, 30, 30, min_trades=100)
                r = run_hybrid(ctx, Path(d) / "successor.json", population=8,
                               generations=2, seed=13)
                runs.append(json.dumps(r["candidates"], sort_keys=True))
        self.assertEqual(runs[0], runs[1], "same seed produced different offspring")


if __name__ == "__main__":
    unittest.main()
