# Genetic Algo — Eight Defect Repairs

**Package:** `genetic_algo_repaired.zip` (33 files)
**Baseline:** the original `Spektre_Trading_Desk_Integrated_2026-11-02.zip` — 31/31 tests passing, and all eight defects present.
**After repair:** `50 passed, 20 subtests passed` from a clean extraction with `PYTHONPATH` unset.

Every test below is written in the direction where the engine **must refuse**. Each one failed against the original package and passes against the repair.

Reproduce everything:

```bash
unzip genetic_algo_repaired.zip && cd genetic_algo
python3 -m pytest tests -q
```

---

## (a) Cost floor

**Defect.** `TradingEngine.evaluate` only checked `cost >= 0`, so `fee_bps=0, slippage_bps=0` was accepted and scored. A zero-cost backtest is a different, easier world, not a conservative one.

**Fix.** `bt/costs.py` reads `min_fee_bps` / `min_slippage_bps` from `desk_config.json` on every call and raises `CostFloorBreach` naming the field and the floor. Enforced at three boundaries: `bt/runner.evaluate` (before the simulator runs), `TradingEngine.evaluate`, and `TradingEngine.research` (before the search starts). Stress costs are re-checked after multiplication.

**Proof.**
```bash
python3 -m pytest tests/test_defects.py::TestCostFloor::test_zero_fee_refused -v
python3 -m pytest tests/test_defects.py::TestCostFloor::test_both_zero_refused_at_engine_boundary -v
python3 -m pytest tests/test_defects.py::TestCostFloor::test_research_refuses_sub_floor_before_search -v
```
`[cost_floor] fee_bps=0.0 below floor 10.0`

---

## (b) Red-team gate

**Defect.** Three separate faults. The gate accepted any truthy return, so an auditor answering `KILL` to everything passed by construction. One unconditional `except` collapsed an auditor crash and a malformed fixture into the same failure. And it was never called on the early-return path, so most runs never executed it.

**Fix.** `bt/verdict.red_team_gate` now:
- matches verdicts **exactly** (`isinstance(actual, str) and actual == expected`) — no truthiness, no coercion;
- requires at least one `CLEAR` **control** fixture, so a KILL-everything auditor is refuted;
- classifies failures per case: `AUDITOR_RAISED` (with the exception type) vs `FIXTURE_INVALID` (look-ahead, duplicate id, unknown verdict) — never conflated;
- returns `refutations` listing every case the lead auditor got wrong, with expected vs actual;
- is called in `TradingEngine.research` **before any early return**, so it executes on every run. Missing fixtures are `NOT_RUN`, which is a veto.

**Proof.**
```bash
python3 -m pytest tests/test_defects.py::TestRedTeamGate::test_kill_everything_auditor_refuted_by_control -v
python3 -m pytest tests/test_defects.py::TestRedTeamGate::test_exact_match_required_not_truthiness -v
python3 -m pytest tests/test_defects.py::TestRedTeamGate::test_auditor_exception_classified_not_swallowed -v
python3 -m pytest tests/test_defects.py::TestRedTeamGate::test_wired_into_runner_every_run -v
```

---

## (c) Survivorship

**Defect.** `survivorship_gate` was computed and then discarded — it was not a member of the veto set, so a genome could pass with survivorship `FAIL`. It also trusted asserted metadata and never inspected the bars.

**Fix.** `survivorship` is now a named member of `bt.verdict.VETOES`, and `gate()` reports `failed_vetoes`. The gate also accepts `bars=` and cross-checks the declared `inactive_tokens` against the observations actually present, so metadata that merely claims coverage is refused.

**Proof.**
```bash
python3 -m pytest tests/test_defects.py::TestSurvivorshipVeto::test_survivorship_is_in_veto_list -v
python3 -m pytest tests/test_defects.py::TestSurvivorshipVeto::test_survivorship_fail_blocks_otherwise_perfect_genome -v
python3 -m pytest tests/test_defects.py::TestSurvivorshipVeto::test_lying_metadata_refused_when_bars_supplied -v
```

---

## (d) Composite terms hardcoded to null

**Defect.** Deflated Sharpe, days without a rug, and rug exposure days were carried as hardcoded nulls. A null that silently scores as zero makes an incomplete run look complete.

**Fix.** `bt/composite.py` either **computes** each term or raises `IncompleteRun` naming the term. `TradingEngine.research` catches it and sets `status: "INCOMPLETE"` with `incomplete: {term, reason}` — never a silent placeholder. The two roles are kept separate per the B6 decision: `days_without_a_rug` is a **primary gate** (a genome ever exposed to a rug is discarded regardless of returns), and the weighted composite is the **ranking metric among survivors only**. Weights come from `desk_config.json`.

**Proof.**
```bash
python3 -m pytest tests/test_defects.py::TestCompositeTerms::test_dsr_not_run_marks_incomplete_not_zero -v
python3 -m pytest tests/test_defects.py::TestCompositeTerms::test_engine_marks_incomplete_when_term_uncomputable -v
python3 -m pytest tests/test_defects.py::TestCompositeTerms::test_all_terms_computed -v
python3 -m pytest tests/test_defects.py::TestCompositeTerms::test_rug_exposure_fails_primary_gate -v
```

---

## (e) Holdout lock

**Defect.** The lock was scoped to the **period**, not the genome. The first genome to reach the holdout burned that calendar window for every later genome, so the file became unusable after one candidate.

**Fix.** `memory.ResearchStore.reserve_holdout` now takes `genome=` and locks on `(genome_id, period)`:
- same genome, same period → **refused**;
- different genome, same period → **allowed** (the period is not burned);
- same genome, different period → **refused** (one look per genome, no window shopping);
- the hash chain still detects tampering, and now also detects **reordering** and malformed lines, naming the line number.

**Proof.**
```bash
python3 -m pytest tests/test_defects.py::TestHoldoutLock::test_different_genome_same_period_allowed -v
python3 -m pytest tests/test_defects.py::TestHoldoutLock::test_same_genome_same_period_refused -v
python3 -m pytest tests/test_defects.py::TestHoldoutLock::test_same_genome_different_period_refused -v
python3 -m pytest tests/test_defects.py::TestHoldoutLock::test_ledger_tampering_detected -v
python3 -m pytest tests/test_defects.py::TestHoldoutLock::test_ledger_reordering_detected -v
```

---

## (f) Package completeness and layout

**Defect.** Modules were never shipped and files were misplaced. The vault archive omitted `memory.py` and both package `__init__.py` files, so a restored snapshot could not import. `bt/costs.py` and `bt/composite.py` did not exist at all.

**Fix.** `bt/costs.py`, `bt/composite.py`, `desk.py`, `desk_config.json` are published. `symbiote.FILES` now lists all 24 runtime files including `memory.py`, `bt/__init__.py`, `security/__init__.py`, `data/__init__.py` and `desk_config.json`. The distribution archive is verified by extracting into a fresh directory with `PYTHONPATH` unset, importing all 20 modules, running `engine.py status`, and running one genome end to end.

**Proof.**
```bash
python3 -m pytest tests/test_package.py::TestPackageCompleteness::test_clean_extraction_imports_and_runs -v
python3 -m pytest tests/test_package.py::TestPackageCompleteness::test_vault_archive_is_self_contained -v
python3 -m pytest tests/test_package.py::TestPackageCompleteness::test_all_modules_import -v
```

---

## (g) PBO mass-tie case

**Defect.** Every in-sample tie was skipped. A planted-overfit candidate set produced 53 tied trials out of 70, leaving 17 usable, and the diagnostic collapsed to `INCONCLUSIVE` — on exactly the case it exists to catch.

**Fix.** `bt/overfit.cscv_pbo` resolves ties deterministically by lexicographic candidate name, counts the tie-broken trials, and reports `tie_fraction`. If ties dominate (more than half of trials), the verdict is `EVALUATED` with `pbo = 1.0` and `verdict_basis: "MASS_TIE_CONSERVATIVE"` — a search that cannot separate its candidates in-sample is treated as maximally overfit, not as unknown. The result is always a usable verdict, and the tie-break is reproducible.

**Proof.**
```bash
python3 -m pytest tests/test_defects.py::TestPBOMassTie::test_planted_overfit_resolves_to_usable_verdict -v
python3 -m pytest tests/test_defects.py::TestPBOMassTie::test_mass_tie_is_conservative_not_permissive -v
python3 -m pytest tests/test_defects.py::TestPBOMassTie::test_tie_break_is_deterministic -v
```

---

## (h) Frozen policy integrity

**Defect.** `FROZEN_POLICY` was a mutable module-level global. A caller could rebind it to a tampered block and `validate_genome` would then accept that block. And any drift produced one indistinguishable `Frozen policy drift or forbidden risk mutation` error, naming nothing.

**Fix.** The policy now lives in `desk_config.json`, read through `desk.py`, which returns a **fresh deep copy of an import-time snapshot** on every call. `security/loader.py` holds no policy global at all. Validation is **per key**: `GenomeRejected` carries `control` and `key`, so a mismatch names the exact key and both values. Hard ceilings (`CEILINGS`) are code constants, not config, so a config edit alone cannot widen them. Unknown and missing frozen keys are named separately.

**Proof.**
```bash
python3 -m pytest tests/test_defects.py::TestFrozenPolicyIntegrity::test_no_mutable_module_global -v
python3 -m pytest tests/test_defects.py::TestFrozenPolicyIntegrity::test_rebinding_module_attributes_cannot_widen_policy -v
python3 -m pytest tests/test_defects.py::TestFrozenPolicyIntegrity::test_per_key_error_names_exact_key -v
python3 -m pytest tests/test_defects.py::TestFrozenPolicyIntegrity::test_unknown_frozen_key_named -v
```

---

## Determinism

Same seed, same parents, same operators produce byte-identical offspring across two runs.

```bash
python3 -m pytest tests/test_package.py::TestDeterminism::test_same_seed_same_offspring -v
```

---

## What this does and does not prove

**Proven:** each of the eight defects is repaired, and each repair is demonstrated by a test that executes the refusal direction. The package imports and runs one genome end to end from a clean extraction with no repair step.

**Not proven:** any run on real market data. The archive ships no market data, so every test here exercises the instrument, not a market. The cost floor is enforced against owner-set values in `desk_config.json`; those values are placeholders pending human ratification. Nothing is deployed, funded, or trading. No private key, seed phrase, or signing credential exists anywhere in this package, and the evolution layer writes to exactly one table.

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized investment advice. This analysis is for informational purposes only and does not constitute investment advice or recommendations. Consult a licensed financial advisor before making investment decisions.
