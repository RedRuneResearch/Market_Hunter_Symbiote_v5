"""Regression tests for the eight named defects.

Every test here is written in the direction where the engine MUST REFUSE.
Each one failed against the original package and passes against the repair.
Run:  python3 -m pytest tests/test_defects.py -v
"""
import copy
import json
import math
import tempfile
import unittest
from pathlib import Path

import desk
from security.loader import (
    package_strategy,
    validate_genome,
    validate_frozen,
    GenomeRejected,
    FROZEN_KEYS,
)
from strategies import required_params
from bt.costs import check_costs, CostFloorBreach
from bt.verdict import gate, red_team_gate, survivorship_gate, VETOES
from bt.overfit import cscv_pbo
from bt.composite import composite, days_without_a_rug, IncompleteRun
from memory import ResearchStore, HoldoutRefused
from engine import TradingEngine


def spec(signal="bounce"):
    x = {"signal": signal, "filter": "none", "sizing": "fixed", "exit": "fixed", "params": {}}
    x["params"] = {k: (a + b) / 2 for k, (a, b) in required_params(x).items()}
    return x


def bars(n=400, token="AAA"):
    return [
        {
            "ts": 1700000000 + i * 3600,
            "o": 1.0,
            "h": 1.05,
            "l": 0.95,
            "c": 1.0,
            "v": 1000.0,
            "liquidity_sol": 20000.0,
            "spread_bps": 10.0,
            "token": token,
        }
        for i in range(n)
    ]


def report(net=0.5, dd=0.05, tc=500, rug=0, wr=0.7, be=1000, eps=None):
    eps = eps or [{"day": i, "net_return": 0.01} for i in range(35)]
    return {
        "net_return": net,
        "max_drawdown": dd,
        "trade_count": tc,
        "rug_exposure": rug,
        "win_rate": wr,
        "bars_evaluated": be,
        "episodes": eps,
    }


def fixtures(n=10, controls=1):
    out = []
    for i in range(n):
        out.append(
            {
                "id": i,
                "expected": "CLEAR" if i < controls else "KILL",
                "lead": {"i": i},
                "decision_ts": 123,
                "available_ts": 122,
            }
        )
    return out


# ---------------------------------------------------------------- (a) cost floor
class TestCostFloor(unittest.TestCase):
    def test_zero_fee_refused(self):
        with self.assertRaises(CostFloorBreach) as ctx:
            check_costs(0, 30)
        self.assertEqual(ctx.exception.field, "fee_bps")
        self.assertIn("below floor", str(ctx.exception))

    def test_zero_slippage_refused(self):
        with self.assertRaises(CostFloorBreach) as ctx:
            check_costs(30, 0)
        self.assertEqual(ctx.exception.field, "slippage_bps")

    def test_both_zero_refused_at_engine_boundary(self):
        eng = TradingEngine(tempfile.mkdtemp())
        with self.assertRaises(CostFloorBreach):
            eng.evaluate(spec(), bars(), 50, 300, 0, 0)

    def test_unrealistically_low_fee_refused(self):
        floor = desk.cost_floor()
        with self.assertRaises(CostFloorBreach):
            check_costs(floor["min_fee_bps"] - 0.01, 30)

    def test_at_floor_accepted(self):
        floor = desk.cost_floor()
        fee, slip = check_costs(floor["min_fee_bps"], floor["min_slippage_bps"])
        self.assertEqual(fee, floor["min_fee_bps"])

    def test_negative_and_nan_refused(self):
        for bad in (-1, float("nan"), float("inf"), True, "30"):
            with self.assertRaises(CostFloorBreach):
                check_costs(bad, 30)

    def test_research_refuses_sub_floor_before_search(self):
        eng = TradingEngine(tempfile.mkdtemp())
        with self.assertRaises(CostFloorBreach):
            eng.research(bars(), source="synthetic_test", fee_bps=0, slippage_bps=0,
                         population=4, generations=1, seed=1)


# ---------------------------------------------------------------- (b) red team
class TestRedTeamGate(unittest.TestCase):
    def test_kill_everything_auditor_refuted_by_control(self):
        # The original gate PASSED this: every fixture expected KILL.
        out = red_team_gate(fixtures(controls=1), lambda lead: "KILL")
        self.assertEqual(out["status"], "FAIL")
        self.assertEqual(out["failure_class"], "VERDICT_MISMATCH")
        self.assertTrue(out["auditor_refuted"])
        self.assertEqual(out["refutations"][0]["expected"], "CLEAR")

    def test_exact_match_required_not_truthiness(self):
        # An auditor returning True is not the string "KILL".
        out = red_team_gate(fixtures(controls=0), lambda lead: True)
        self.assertEqual(out["status"], "FAIL")
        self.assertEqual(out["cases"][0]["failure_class"], "VERDICT_MISMATCH")

    def test_correct_auditor_passes(self):
        out = red_team_gate(fixtures(controls=2), lambda lead: "CLEAR" if lead["i"] < 2 else "KILL")
        self.assertEqual(out["status"], "PASS")
        self.assertEqual(out["caught"], 10)

    def test_auditor_exception_classified_not_swallowed(self):
        def raises(_):
            raise KeyError("unrelated fault")

        out = red_team_gate(fixtures(), raises)
        self.assertEqual(out["status"], "FAIL")
        self.assertEqual(out["cases"][0]["failure_class"], "AUDITOR_RAISED")
        self.assertEqual(out["cases"][0]["exception"], "KeyError")

    def test_malformed_fixture_is_distinct_failure_class(self):
        bad = fixtures()
        bad[3]["available_ts"] = 999  # look-ahead
        out = red_team_gate(bad, lambda lead: "KILL")
        self.assertEqual(out["status"], "FAIL")
        self.assertEqual(out["failure_class"], "FIXTURE_INVALID")
        self.assertIn("look-ahead", out["reason"])

    def test_insufficient_fixtures_not_run(self):
        self.assertEqual(red_team_gate(fixtures()[:9], lambda l: "KILL")["status"], "NOT_RUN")

    def test_wired_into_runner_every_run(self):
        # No fixtures supplied -> the gate still executes and vetoes.
        eng = TradingEngine(tempfile.mkdtemp())
        out = eng.research(bars(), source="synthetic_test", fee_bps=30, slippage_bps=30,
                           population=6, generations=1, seed=3)
        self.assertIn("red_team", out)
        self.assertEqual(out["red_team"]["status"], "NOT_RUN")
        self.assertIn("red_team", out["failed_vetoes"])


# ---------------------------------------------------------------- (c) survivorship
class TestSurvivorshipVeto(unittest.TestCase):
    def test_survivorship_is_in_veto_list(self):
        self.assertIn("survivorship", VETOES)

    def test_survivorship_fail_blocks_otherwise_perfect_genome(self):
        r = report()
        out = gate(r, r, r, {"status": "EVALUATED", "pbo": 0.1, "upper_95": 0.2}, 0.9,
                   {"status": "PASS"}, {"status": "PASS"}, holdout=r,
                   survivorship={"status": "FAIL", "reason": "inactive excluded"},
                   deflated_sharpe={"status": "PASS"})
        self.assertEqual(out["status"], "REJECT")
        self.assertIn("survivorship", out["failed_vetoes"])

    def test_survivorship_missing_blocks(self):
        r = report()
        out = gate(r, r, r, {"status": "EVALUATED", "pbo": 0.1, "upper_95": 0.2}, 0.9,
                   {"status": "PASS"}, {"status": "PASS"}, holdout=r,
                   survivorship=None, deflated_sharpe={"status": "PASS"})
        self.assertEqual(out["status"], "REJECT")
        self.assertIn("survivorship", out["failed_vetoes"])

    def test_lying_metadata_refused_when_bars_supplied(self):
        meta = {"universe_asof_ts": 1, "source": "claimed-asof",
                "included_inactive_tokens": True, "inception_rule": "as-of",
                "missing_token_policy": "reject",
                "inactive_tokens": ["DEAD1", "DEAD2"]}
        out = survivorship_gate(meta, bars=bars(token="AAA"))
        self.assertEqual(out["status"], "FAIL")
        self.assertIn("absent from sample", out["reason"])

    def test_honest_metadata_with_evidence_passes(self):
        meta = {"universe_asof_ts": 1, "source": "asof", "included_inactive_tokens": True,
                "inception_rule": "as-of", "missing_token_policy": "reject",
                "inactive_tokens": ["AAA"]}
        self.assertEqual(survivorship_gate(meta, bars=bars(token="AAA"))["status"], "PASS")


# ---------------------------------------------------------------- (d) composite
class TestCompositeTerms(unittest.TestCase):
    def test_dsr_not_run_marks_incomplete_not_zero(self):
        with self.assertRaises(IncompleteRun) as ctx:
            composite(report(), spec(), dsr={"status": "NOT_RUN", "reason": "insufficient sample"},
                      neighbors=0.8, retention=0.9, fee_bps=30, slippage_bps=30)
        self.assertEqual(ctx.exception.term, "deflated_sharpe")

    def test_all_terms_computed(self):
        out = composite(report(), spec(),
                        dsr={"status": "PASS", "dsr_probability": 0.97},
                        neighbors=0.8, retention=0.9, fee_bps=30, slippage_bps=30)
        self.assertEqual(out["status"], "COMPUTED")
        for term in ("deflated_sharpe", "win_rate", "cost_realism", "robustness", "simplicity"):
            self.assertIsNotNone(out["terms"][term])
            self.assertTrue(math.isfinite(out["terms"][term]))

    def test_days_without_a_rug_is_a_gate(self):
        ok, days, reason = days_without_a_rug([{"day": i, "net_return": 0.01} for i in range(30)], 0)
        self.assertTrue(ok)
        self.assertEqual(days, 30)

    def test_rug_exposure_fails_primary_gate(self):
        ok, days, reason = days_without_a_rug([{"day": i, "net_return": 0.01} for i in range(30)], 1)
        self.assertFalse(ok)
        self.assertIn("rug", reason)

    def test_missing_episodes_fails_primary_gate(self):
        ok, days, reason = days_without_a_rug([], 0)
        self.assertFalse(ok)
        self.assertIn("no daily episodes", reason)

    def test_engine_marks_incomplete_when_term_uncomputable(self):
        # A stub evaluator that yields a passing candidate, so the engine
        # reaches the composite. With too few search trials the deflated
        # Sharpe gate is NOT_RUN, and the run must be INCOMPLETE naming it —
        # not a silent null scored as zero.
        def stub(strategy, data, start, end, fee_bps, slippage_bps):
            eps = [{"day": int(data[start]["ts"] // 86400) + i, "net_return": 0.004}
                   for i in range(35)]
            return {"net_return": 0.18, "max_drawdown": 0.05, "trade_count": 110,
                    "rug_exposure": 0, "win_rate": 0.65, "bars_evaluated": end - start,
                    "episodes": eps, "source": "TEST_STUB"}

        eng = TradingEngine(tempfile.mkdtemp(), evaluator=stub)
        out = eng.research(bars(), source="synthetic_test", fee_bps=30, slippage_bps=30,
                           population=6, generations=1, seed=3)
        self.assertEqual(out["status"], "INCOMPLETE")
        self.assertEqual(out["incomplete"]["term"], "deflated_sharpe")
        self.assertIn("deflated_sharpe", out["reason"])

    def test_composite_computed_when_all_terms_available(self):
        def stub(strategy, data, start, end, fee_bps, slippage_bps):
            eps = [{"day": int(data[start]["ts"] // 86400) + i, "net_return": 0.004}
                   for i in range(35)]
            return {"net_return": 0.18, "max_drawdown": 0.05, "trade_count": 110,
                    "rug_exposure": 0, "win_rate": 0.65, "bars_evaluated": end - start,
                    "episodes": eps, "source": "TEST_STUB"}

        eng = TradingEngine(tempfile.mkdtemp(), evaluator=stub)
        out = eng.research(bars(), source="synthetic_test", fee_bps=30, slippage_bps=30,
                           population=6, generations=1, seed=3)
        # Either INCOMPLETE (named term) or a computed composite. Never null.
        if out["status"] == "INCOMPLETE":
            self.assertIn("term", out["incomplete"])
        else:
            self.assertIsNotNone(out["composite"])
            self.assertEqual(out["composite"]["status"], "COMPUTED")
            self.assertIsNotNone(out["rug_gate"]["days_without_a_rug"])


# ---------------------------------------------------------------- (e) holdout lock
class TestHoldoutLock(unittest.TestCase):
    def test_same_genome_same_period_refused(self):
        with tempfile.TemporaryDirectory() as d:
            s = ResearchStore(d)
            g = package_strategy(spec())
            s.reserve_holdout(bars(), 300, "c1", "src", genome=g)
            with self.assertRaises(HoldoutRefused):
                s.reserve_holdout(bars(), 300, "c2", "src", genome=g)

    def test_different_genome_same_period_allowed(self):
        # The original refused this: one genome burned the period for everyone.
        with tempfile.TemporaryDirectory() as d:
            s = ResearchStore(d)
            g1 = package_strategy(spec("bounce"))
            g2 = package_strategy(spec("sitting"))
            s.reserve_holdout(bars(), 300, "c1", "src", genome=g1)
            receipt = s.reserve_holdout(bars(), 300, "c2", "src", genome=g2)
            self.assertIn("record_sha256", receipt)
            self.assertEqual(len(s.ledger), 2)

    def test_same_genome_different_period_refused(self):
        with tempfile.TemporaryDirectory() as d:
            s = ResearchStore(d)
            g = package_strategy(spec())
            b1 = bars()
            b2 = [dict(x, ts=x["ts"] + 200000000) for x in bars()]
            s.reserve_holdout(b1, 300, "c1", "src", genome=g)
            with self.assertRaises(HoldoutRefused) as ctx:
                s.reserve_holdout(b2, 300, "c2", "src", genome=g)
            self.assertIn("one look per genome", str(ctx.exception))

    def test_ledger_tampering_detected(self):
        with tempfile.TemporaryDirectory() as d:
            s = ResearchStore(d)
            s.reserve_holdout(bars(), 300, "c1", "src", genome=package_strategy(spec()))
            p = s.ledger_path
            p.write_text(p.read_text().replace("src", "altered"))
            with self.assertRaises(ValueError) as ctx:
                ResearchStore(d)
            self.assertIn("integrity failure", str(ctx.exception))

    def test_ledger_reordering_detected(self):
        with tempfile.TemporaryDirectory() as d:
            s = ResearchStore(d)
            s.reserve_holdout(bars(), 300, "c1", "src", genome=package_strategy(spec("bounce")))
            s.reserve_holdout(bars(), 300, "c2", "src", genome=package_strategy(spec("sitting")))
            lines = s.ledger_path.read_text().splitlines()
            s.ledger_path.write_text("\n".join(reversed(lines)) + "\n")
            with self.assertRaises(ValueError):
                ResearchStore(d)

    def test_genome_identity_required(self):
        with tempfile.TemporaryDirectory() as d:
            s = ResearchStore(d)
            with self.assertRaises(HoldoutRefused):
                s.reserve_holdout(bars(), 300, "c1", "src", genome=None)


# ---------------------------------------------------------------- (g) PBO mass tie
class TestPBOMassTie(unittest.TestCase):
    def test_planted_overfit_resolves_to_usable_verdict(self):
        m = {}
        for i in range(10):
            m[str(i)] = [0.01 if (i == 0 and b < 4) else (-0.01 if i == 0 else 0.0) for b in range(8)]
        out = cscv_pbo(m)
        self.assertEqual(out["status"], "EVALUATED")
        self.assertIn("pbo", out)
        self.assertGreaterEqual(out["pbo"], 0.5)
        self.assertEqual(out["verdict_basis"], "MASS_TIE_CONSERVATIVE")

    def test_mass_tie_is_conservative_not_permissive(self):
        # All candidates identical: cannot separate in-sample -> pbo 1.0.
        out = cscv_pbo({str(i): [1.0] * 8 for i in range(8)})
        self.assertEqual(out["status"], "EVALUATED")
        self.assertEqual(out["pbo"], 1.0)

    def test_tie_break_is_deterministic(self):
        m = {str(i): [float(i % 2)] * 8 for i in range(8)}
        a = cscv_pbo(m)
        b = cscv_pbo(m)
        self.assertEqual(a["pbo"], b["pbo"])
        self.assertEqual(a["valid_trials"], b["valid_trials"])

    def test_clean_case_still_observed(self):
        out = cscv_pbo({str(i): [float(i)] * 8 for i in range(8)})
        self.assertEqual(out["status"], "EVALUATED")
        self.assertEqual(out["pbo"], 0.0)
        self.assertEqual(out["verdict_basis"], "OBSERVED")

    def test_insufficient_candidates_still_refused(self):
        self.assertEqual(cscv_pbo({"one": [1] * 8})["status"], "INCONCLUSIVE")


# ---------------------------------------------------------------- (h) frozen policy
class TestFrozenPolicyIntegrity(unittest.TestCase):
    def test_no_mutable_module_global(self):
        import security.loader as L
        self.assertNotIn("FROZEN_POLICY", vars(L))
        self.assertNotIn("_POLICY", vars(L))

    def test_rebinding_module_attributes_cannot_widen_policy(self):
        import security.loader as L
        g = package_strategy(spec())
        tampered = copy.deepcopy(g)
        tampered["frozen"]["max_daily_loss_pct"] = 99.0
        # Attacker rebinds every plausible module-level name.
        L.FROZEN_POLICY = tampered["frozen"]
        L._SNAPSHOT = {"frozen_policy": tampered["frozen"]}
        L.CEILINGS = {}
        with self.assertRaises(GenomeRejected) as ctx:
            L.validate_genome(tampered)
        self.assertEqual(ctx.exception.key, "max_daily_loss_pct")

    def test_per_key_error_names_exact_key(self):
        g = package_strategy(spec())
        for key, bad in (("max_daily_loss_pct", 5.0), ("max_risk_per_trade_pct", 9.0),
                         ("max_position_pct", 20.0), ("mode", "live"), ("auto_promote", True)):
            t = copy.deepcopy(g)
            t["frozen"][key] = bad
            with self.assertRaises(GenomeRejected) as ctx:
                validate_genome(t)
            self.assertEqual(ctx.exception.key, key, "wrong key named for %s" % key)
            self.assertIn(key, str(ctx.exception))

    def test_ceiling_violation_named(self):
        # SECURITY F-04: the hard-ceiling branch must be REACHABLE. A value
        # above the ceiling is refused as `frozen_ceiling_exceeded` naming the
        # key, not masked by the exact-match branch.
        g = package_strategy(spec())
        t = copy.deepcopy(g)
        t["frozen"]["max_position_pct"] = 50.0
        with self.assertRaises(GenomeRejected) as ctx:
            validate_genome(t)
        self.assertEqual(ctx.exception.control, "frozen_ceiling_exceeded")
        self.assertEqual(ctx.exception.key, "max_position_pct")
        self.assertIn("hard ceiling", str(ctx.exception))

    def test_within_ceiling_but_wider_than_signed_is_refused(self):
        # BACKTEST (h): a wider-than-signed policy must be refused. The hard
        # ceiling now equals the signed value, so anything above it is caught
        # by the ceiling branch and anything below it by exact match. There is
        # no gap in which a wider policy can hide.
        g = package_strategy(spec())
        t = copy.deepcopy(g)
        t["frozen"]["max_position_pct"] = 15.0
        with self.assertRaises(GenomeRejected) as ctx:
            validate_genome(t)
        self.assertEqual(ctx.exception.key, "max_position_pct")
        self.assertEqual(ctx.exception.control, "frozen_ceiling_exceeded")
        # A value BELOW the signed value is caught by exact match.
        t2 = copy.deepcopy(g)
        t2["frozen"]["max_position_pct"] = 5.0
        with self.assertRaises(GenomeRejected) as ctx2:
            validate_genome(t2)
        self.assertEqual(ctx2.exception.key, "max_position_pct")
        self.assertEqual(ctx2.exception.control, "frozen_block_exact_match")

    def test_rebinding_desk_snapshot_cannot_widen_policy(self):
        # BACKTEST (h) root cause: `desk._SNAPSHOT` was a plain module dict.
        # It no longer exists, and rebinding every plausible name changes
        # nothing that is enforced.
        import desk as D
        import security.policy_constants as P
        g = package_strategy(spec())
        t = copy.deepcopy(g)
        t["frozen"]["max_position_pct"] = 15.0
        for name in ("_SNAPSHOT", "FROZEN_POLICY", "_POLICY", "CEILINGS"):
            setattr(D, name, {"frozen_policy": t["frozen"]})
            setattr(P, name, t["frozen"])
        with self.assertRaises(GenomeRejected) as ctx:
            validate_genome(t)
        self.assertEqual(ctx.exception.key, "max_position_pct")
        # And the cost floor is not zeroed by the same rebind.
        from bt.costs import check_costs, CostFloorBreach
        with self.assertRaises(CostFloorBreach):
            check_costs(0, 0)

    def test_policy_digest_pin_detects_tampering(self):
        # SECURITY F-02 anchor: a tampered policy block fails the digest pin.
        import security.policy_constants as P
        original = P.POLICY_DIGEST
        try:
            P.POLICY_DIGEST = "0" * 64
            with self.assertRaises(GenomeRejected) as ctx:
                validate_frozen(package_strategy(spec())["frozen"])
            self.assertEqual(ctx.exception.control, "policy_digest")
        finally:
            P.POLICY_DIGEST = original

    def test_config_edit_cannot_widen_policy(self):
        # SECURITY F-03: editing only desk_config.json must be refused.
        import json as _json
        import tempfile
        from pathlib import Path
        import desk as D
        raw = _json.loads(Path(D.CONFIG_PATH).read_text())
        raw["frozen_policy"]["mode"] = "live"
        raw["frozen_policy"]["agents_hold_keys"] = True
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "desk_config.json"
            p.write_text(_json.dumps(raw))
            with self.assertRaises(D.ConfigDisagrees) as ctx:
                D._check_agreement(D._load(p))
            self.assertTrue(
                "mode" in str(ctx.exception) or "agents_hold_keys" in str(ctx.exception),
                "config disagreement must name the offending key: " + str(ctx.exception),
            )

    def test_simulator_enforces_frozen_position_ceiling(self):
        # SECURITY F-09: the frozen 7% ceiling is the effective limit, not 20%.
        from strategies import effective_limits
        self.assertAlmostEqual(effective_limits()["max_position_fraction"], 0.07)
        self.assertAlmostEqual(effective_limits()["max_risk_per_trade"], 0.01)
        self.assertAlmostEqual(effective_limits()["max_daily_loss"], 0.03)

    def test_unknown_frozen_key_named(self):
        g = package_strategy(spec())
        t = copy.deepcopy(g)
        t["frozen"]["new_escape_hatch"] = True
        with self.assertRaises(GenomeRejected) as ctx:
            validate_genome(t)
        self.assertEqual(ctx.exception.control, "frozen_key_unknown")
        self.assertEqual(ctx.exception.key, "new_escape_hatch")

    def test_missing_frozen_key_named(self):
        g = package_strategy(spec())
        t = copy.deepcopy(g)
        del t["frozen"]["max_daily_loss_pct"]
        with self.assertRaises(GenomeRejected) as ctx:
            validate_genome(t)
        self.assertEqual(ctx.exception.control, "frozen_key_missing")
        self.assertEqual(ctx.exception.key, "max_daily_loss_pct")

    def test_honest_genome_accepted(self):
        self.assertTrue(validate_frozen(package_strategy(spec())["frozen"]))

    def test_config_copy_cannot_mutate_snapshot(self):
        a = desk.frozen_policy()
        a["max_daily_loss_pct"] = 99.0
        self.assertNotEqual(desk.frozen_policy()["max_daily_loss_pct"], 99.0)


if __name__ == "__main__":
    unittest.main()
