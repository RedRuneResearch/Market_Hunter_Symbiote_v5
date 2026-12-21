# TEST_RECORD.md — every test and verification actually run

**Package:** `genetic_algo` (Genetic Algo engine)
**Verified by:** QUANT, 2026-11-06
**Environment:** Python 3.11.15, pytest 9.2.0, Debian Linux, 1 vCPU / 2 GB
**Method:** the delivered ZIP was extracted into a **fresh directory** and every
command below was run there with `PYTHONPATH` unset (`env -u PYTHONPATH`), so
nothing resolves from the working tree that produced it.

All commands are run from inside the extracted `genetic_algo/` directory.

---

## 1. Clean extraction and module import

**Command**
```bash
unzip -q genetic_algo_engine.zip && cd genetic_algo
env -u PYTHONPATH python3 -c "<import all 37 runtime modules>"
```

**Input:** the delivered ZIP, extracted into an empty directory.
**Output:** `imported OK: 37 / 37`
**Result:** ✅ **PASS** — every runtime module imports with no `PYTHONPATH` and no
repair step. The 37 modules cover the engine core, the `evo/` layer, `learning/`,
`live/`, `proposals/`, `selfbacktest/`, `security/` and `bt/`.

---

## 2. Full test suite — as delivered

**Command**
```bash
env -u PYTHONPATH python3 -m pytest tests -q
```

**Output**
```
55 passed, 1 warning, 20 subtests passed in 3.24s
```

**Result:** ✅ **PASS** — 55 tests, 20 subtests. The single warning is a pytest
deprecation notice from a third-party plugin (`anyio`), not from the engine.

**Test inventory (55 tests):**

| Class | Tests | What it proves |
|---|---|---|
| `TestCostFloor` | 7 | sub-floor fee/slippage refused before scoring |
| `TestRedTeamGate` | 7 | exact-match verdicts, control fixture, no swallowed exceptions |
| `TestSurvivorshipVeto` | 5 | survivorship is a real veto, lying metadata refused |
| `TestCompositeTerms` | 7 | no silent nulls; `days_without_a_rug` is a gate |
| `TestHoldoutLock` | 6 | one look per genome; tamper and reorder detected |
| `TestPBOMassTie` | 5 | mass-tie resolves conservatively, deterministically |
| `TestFrozenPolicyIntegrity` | 13 | the frozen wall (see §4) |
| `TestPackageCompleteness` | 4 | clean extraction imports and runs |
| `TestDeterminism` | 1 | same seed → same offspring |

---

## 3. Named test classes, run individually

**Command**
```bash
env -u PYTHONPATH python3 -m pytest tests/test_defects.py::TestFrozenPolicyIntegrity -v
env -u PYTHONPATH python3 -m pytest tests/test_package.py::TestDeterminism -v
env -u PYTHONPATH python3 -m pytest tests/test_package.py::TestPackageCompleteness -v
```

**Output**
```
TestFrozenPolicyIntegrity .......... 13 passed
TestDeterminism ....................  1 passed
TestPackageCompleteness ............  4 passed, 20 subtests passed
```

**Result:** ✅ **PASS** on all three.

---

## 4. Tampered frozen block — independent check (not the shipped test)

**Command** — an independent harness that packages a valid genome, then alters
one frozen key at a time and calls `validate_genome`:

```bash
env -u PYTHONPATH python3 - <<'PY'
import copy
from security.loader import package_strategy, validate_genome, GenomeRejected
from strategies import required_params
def spec():
    x = {"signal":"bounce","filter":"none","sizing":"fixed","exit":"fixed","params":{}}
    x["params"] = {k:(a+b)/2 for k,(a,b) in required_params(x).items()}
    return x
base = package_strategy(spec(), generation=1, origin="engine:seed")
for key, val in [("max_position_pct",15.0),("max_daily_loss_pct",99.0),
                 ("mode","live"),("agents_hold_keys",True),
                 ("requires_signature_for",["sign_transaction"])]:
    g = copy.deepcopy(base); g["frozen"][key] = val
    try:
        validate_genome(g); print(key, "ACCEPTED <-- FAIL")
    except GenomeRejected as e:
        print(key, "REFUSED", "[%s] %s" % (e.control, e.key))
PY
```

**Output**
```
max_position_pct         REFUSED  [frozen_ceiling_exceeded] max_position_pct
max_daily_loss_pct       REFUSED  [frozen_ceiling_exceeded] max_daily_loss_pct
mode                     REFUSED  [frozen_block_exact_match] mode
agents_hold_keys         REFUSED  [frozen_block_exact_match] agents_hold_keys
requires_signature_for   REFUSED  [frozen_block_exact_match] requires_signature_for
```

**Result:** ✅ **PASS — 5/5 refused, each naming the exact key.** Note the two
distinct controls: a value above the hard ceiling is refused as
`frozen_ceiling_exceeded` (the ceiling branch is reachable, not dead code), and a
value that is within the ceiling but differs from the signed value is refused as
`frozen_block_exact_match`. The genome never reaches the fitness function.

---

## 5. Determinism — the defect, then the fix

### 5a. As delivered — FAIL

**Command**
```bash
for i in 1 2 3; do rm -rf /tmp/det$i; \
  env -u PYTHONPATH python3 engine_entrypoint.py learn --generations 1 \
    --population 12 --seed 42 --state /tmp/det$i; done
```

**Output**
```
veto_rate 0.75                best ['g-1c0a36a9fcbb', 'g-118d042baaac', 'g-e00f6c14a544']
veto_rate 0.9166666666666666  best ['g-8c05966f0097']
veto_rate 0.9166666666666666  best ['g-6e593c4adccc']
```

**Result:** ❌ **FAIL** — same seed, three different results. Root cause and fix
in `PATCHES.md` D-1.

### 5b. After the fix — PASS

**Command**
```bash
for i in 1 2 3 4; do rm -rf /tmp/fix$i; \
  env -u PYTHONPATH python3 engine_entrypoint.py learn --generations 1 \
    --population 12 --seed 42 --state /tmp/fix$i; done
sha256sum /tmp/fix*/lineage.jsonl /tmp/fix*/genome_registry.json
```

**Output**
```
veto_rate 0.9166666666666666 best ['g-5c78df271984']   (x4, identical)

25604ff2823204197f5fab04ff98034d74bbf5801133eec9c69ce45e6892f7aa  lineage.jsonl  (x4)
c15a32fd30c2ea93dac09e960818a30c99b7fd521bb4f18f819a9169e90c5e9c  genome_registry.json  (x4)
```

**Result:** ✅ **PASS** — four separate processes produce byte-identical lineage
and registry files.

---

## 6. Lineage replay — the defect, then the fix

### 6a. As delivered — FAIL

**Command** — replay every lineage record of a 3-generation run:
```bash
env -u PYTHONPATH python3 -c "<replay all records from /tmp/gen3/lineage.jsonl>"
```

**Output**
```
replay error g-f908d070143e ValueError unknown operator in lineage record: 'pso'
replay error g-57821a971c72 ValueError unknown operator in lineage record: 'pso'
```

**Result:** ❌ **FAIL** — PSO-derived genomes were not reconstructable at all.

### 6b. After the D-2 fix — replay runs, but reproduces the WRONG child

**Output**
```
replay == recorded child : 2
replay != recorded child : 3
```

**Result:** ❌ **FAIL** — this is what exposed D-3 (the record did not carry the
RNG stream position).

### 6c. After the D-3 fix — PASS

**Command**
```bash
env -u PYTHONPATH python3 -m pytest tests/test_quant_fixes.py -v
```

**Output**
```
TestEvidenceSourceIsProcessStable::test_lineage_is_byte_identical_across_processes PASSED
TestEvidenceSourceIsProcessStable::test_same_seed_same_result_across_processes PASSED
TestLineageReplayReproducesChild::test_every_bred_genome_replays_to_its_recorded_child PASSED
TestLineageReplayReproducesChild::test_pso_record_replays_deterministically PASSED
TestLineageReplayReproducesChild::test_pso_record_without_two_parents_is_refused PASSED
5 passed
```

**Result:** ✅ **PASS** — every checkpointed, bred genome replays to its recorded
child byte-for-byte.

---

## 7. One generation with elitism, and a 3-generation run

**Command**
```bash
env -u PYTHONPATH python3 engine_entrypoint.py learn --generations 3 \
  --population 16 --seed 42 --state /tmp/gen3
```

**Output (registry)**
```
gen 1: pop=16 survivors=2 veto_rate=0.8750 best=['g-5c78df271984','g-6d72ddff6751']
gen 2: pop=16 survivors=8 veto_rate=0.5000 best=['g-ae297a9db1f7','g-5c78df271984','g-b6ec36c06082']
gen 3: pop=16 survivors=6 veto_rate=0.6250 best=['g-ae297a9db1f7','g-5c78df271984','g-b6ec36c06082']
```

**Elitism:** ✅ **PASS** — gen-2 carries gen-1's survivors forward, and gen-3
carries gen-2's. Elites are registered with `origin=engine:elite`.

**Operator coverage across the run:** ✅ all seven origins exercised —
`engine:seed` (16), `engine:elite` (5), `engine:local_search` (9), `engine:pso`
(6), `engine:mutation` (9), `engine:crossover` (2), `engine:immigration` (1).
Six operator types recorded: `local_search`, `pso`, `perturb`, `structural`,
`resample_params`, `slot_crossover`.

**Reports:** ✅ `reports/gen-1.md`, `gen-2.md`, `gen-3.md` written, each with a
headline table, a veto-reason table and a **lineage table** (genome_id, gen,
parents, operators, status, score, failed vetoes).

**Veto rate — reported honestly, and it is NOT monotonic.** 0.8750 → 0.5000 →
0.6250. The engine's own README cites a 0.75 → 0.5625 → 0.375 decline from an
earlier run; that is **not** reproduced here. The veto rate is a property of the
search space and the seed, not a guaranteed learning curve, and it is reported
per generation precisely so a run that is searching in the wrong space is
visible. This run's veto reasons were dominated by `wilson`, `pbo` and
`deflated_sharpe`.

---

## 8. Static safety scan — no code execution, no network

**Command** — an independent AST scan of 12 core files for `eval`, `exec`,
`compile`, `__import__`, dynamic import, and network/subprocess imports:

```bash
env -u PYTHONPATH python3 - <<'PY'
import ast, pathlib
CORE = ["evo/loader.py","evo/validate.py","evo/operators.py","evo/fitness.py",
        "evo/loop.py","security/loader.py","security/policy_constants.py","desk.py",
        "strategies.py","engine_entrypoint.py","proposals/packet.py",
        "selfbacktest/walkforward.py"]
BANNED_CALLS = {"eval","exec","compile","__import__"}
BANNED_MODULES = {"socket","urllib","http","requests","ftplib","telnetlib",
                  "smtplib","subprocess","ctypes","pickle","marshal"}
viol=[]; checked=0
for rel in CORE:
    p=pathlib.Path(rel); checked+=1
    for node in ast.walk(ast.parse(p.read_text(), filename=rel)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
           and node.func.id in BANNED_CALLS:
            viol.append((rel,"call:"+node.func.id,node.lineno))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
           and node.func.attr in ("import_module","load_module","exec_module"):
            viol.append((rel,"dynamic-import:"+node.func.attr,node.lineno))
        if isinstance(node,(ast.Import,ast.ImportFrom)):
            names=[a.name.split(".")[0] for a in node.names] if isinstance(node,ast.Import) \
                  else [(node.module or "").split(".")[0]]
            for n in names:
                if n in BANNED_MODULES: viol.append((rel,"import:"+n,node.lineno))
print("files checked:",checked); print("violations:",len(viol))
print("VERDICT:","PASS" if not viol else "FAIL")
PY
```

**Output**
```
files checked: 12
violations: 0
VERDICT: PASS
```

**Result:** ✅ **PASS** — the genome is data, never code. No `eval`, no `exec`, no
dynamic import, no network module, no `pickle`. The RNG-state serialisation added
in D-3 uses plain JSON for exactly this reason.

---

## 9. Live journal idempotency and attribution

**Command** — ingest a 60-trade JSONL file twice, then attribute outcomes:

```bash
env -u PYTHONPATH python3 - <<'PY'
import json, tempfile, pathlib
from live.journal import TradeJournal
from live.attribution import attribute, losing_regimes
lines=[json.dumps({"trade_id":"T-%03d"%i,"strategy_id":"g-demo",
  "entry_ts":1700000000+i*3600,"exit_ts":1700000000+i*3600+1800,
  "net_return":-0.01 if i%3==2 else 0.004,
  "regime_id":["trend","chop","high_vol"][i%3]}) for i in range(60)]
with tempfile.TemporaryDirectory() as d:
    p=pathlib.Path(d)/"trades.jsonl"; p.write_text("\n".join(lines)+"\n")
    j=TradeJournal(pathlib.Path(d)/"journal.jsonl")
    print("first ingest :", j.ingest(p))
    print("second ingest:", j.ingest(p))
    print("losing regimes:", losing_regimes(attribute(j.trades)))
PY
```

**Output**
```
first ingest : new=60 skipped=0
second ingest: new=0 skipped=60
losing regimes: [{'strategy_id': 'g-demo', 'regime_id': 'high_vol',
                  'episodes': 20, 'mean_net_return': -0.01, 'wilson_lower_95': 0.0}]
```

**Result:** ✅ **PASS** — ingestion is idempotent on `trade_id` (60 new, then 0
new / 60 skipped), and the losing regime is attributed correctly.

---

## 10. Packet transparency gate

**Command** — build a packet with a tested proposal, then with an untested one:

```bash
env -u PYTHONPATH python3 -c "<build_packet with tests, then without>"
```

**Output**
```
proposal WITH tests    -> packet built: HEAD_OF_DESK_PROPOSAL/1.0.0
proposal WITHOUT tests -> REFUSED: a proposal must carry the tests it ran;
                          an empty test list is not a proposal
```

**Result:** ✅ **PASS** — the transparency obligation is structural, not a
convention. A proposal without tests cannot be emitted.

---

## 11. Final full suite — after all three fixes

**Command**
```bash
env -u PYTHONPATH python3 -m pytest tests -q
```

**Output**
```
60 passed, 1 warning, 20 subtests passed in 5.18s
```

**Result:** ✅ **PASS** — 55 original tests plus the 5 new regression tests in
`tests/test_quant_fixes.py`. No original test was weakened or removed.

---

## Summary of results

| # | Check | Result |
|---|---|---|
| 1 | Clean extraction, 37/37 modules import | ✅ PASS |
| 2 | Full suite as delivered (55 tests) | ✅ PASS |
| 3 | Named test classes individually | ✅ PASS |
| 4 | Tampered frozen block, 5/5 refused by name | ✅ PASS |
| 5a | Determinism as delivered | ❌ FAIL → fixed |
| 5b | Determinism after fix, 4 processes byte-identical | ✅ PASS |
| 6a | Lineage replay as delivered | ❌ FAIL → fixed |
| 6b | Replay reproduces wrong child | ❌ FAIL → fixed |
| 6c | Replay after fix, byte-for-byte | ✅ PASS |
| 7 | One generation with elitism + 3-gen run + reports | ✅ PASS |
| 8 | Static safety, 12 files, 0 violations | ✅ PASS |
| 9 | Journal idempotency + attribution | ✅ PASS |
| 10 | Packet transparency gate | ✅ PASS |
| 11 | Final full suite (60 tests) | ✅ PASS |

**Three defects were found and fixed; all three were in the reproducibility path.**
Everything else passed as delivered.

---

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized
investment advice. This analysis is for informational purposes only and does not
constitute investment advice or recommendations. Consult a licensed financial
advisor before making investment decisions.
