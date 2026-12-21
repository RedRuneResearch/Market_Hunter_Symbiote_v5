# PATCHES.md — defects found and fixed during packaging

**Package:** `genetic_algo` (Genetic Algo engine)
**Baseline:** `genetic_algo_engine.zip` as delivered 2026-11-06 (QUANT delivery)
**Patched by:** QUANT, 2026-11-06
**Scope:** three defects, all in the **reproducibility** requirement. No risk limit,
frozen policy value, cost floor, or approval line was touched. The frozen wall is
unchanged and still refuses tampering (see `TEST_RECORD.md` §4).

Each defect below was found by running the engine, not by reading it. Each fix is
covered by a regression test in `tests/test_quant_fixes.py`, written in the
direction where the engine **must** be reproducible. All three tests failed
against the delivered package and pass against this one.

---

## D-1 — Diagnostic evidence source was not process-stable

**File:** `engine_entrypoint.py`
**Severity:** high — it silently broke the engine's own determinism requirement.

**Symptom.** Two runs of the same seed in two separate processes produced
different results. Three consecutive runs at `--seed 42 --population 12`:

```
veto_rate 0.75                best ['g-1c0a36a9fcbb', 'g-118d042baaac', 'g-e00f6c14a544']
veto_rate 0.9166666666666666  best ['g-8c05966f0097']
veto_rate 0.9166666666666666  best ['g-6e593c4adccc']
```

**Cause.** `make_evidence_source` seeded its per-genome diagnostic RNG from the
builtin `hash()`:

```python
local = random.Random(hash(key) & 0xFFFFFFFF)
```

Python salts string hashing per process (`PYTHONHASHSEED`), so the same genome
produced different evidence in every new process. Confirmed directly:

```
$ for i in 1 2 3; do python3 -c "print(hash('{\"signal\": \"bounce\"}') & 0xFFFFFFFF)"; done
3569148102
3193007134
4124395805
```

**Fix.** Seed from a stable digest instead of the salted builtin:

```python
local = random.Random(
    int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big")
)
```

**Evidence after the fix** — four separate processes, same seed:

```
veto_rate 0.9166666666666666 best ['g-5c78df271984']   (x4, identical)

sha256 lineage.jsonl  (all four runs)
25604ff2823204197f5fab04ff98034d74bbf5801133eec9c69ce45e6892f7aa

sha256 genome_registry.json  (all four runs)
c15a32fd30c2ea93dac09e960818a30c99b7fd521bb4f18f819a9169e90c5e9c
```

**Reproduce:**
```bash
cd genetic_algo
for i in 1 2 3 4; do rm -rf /tmp/fix$i; \
  env -u PYTHONPATH python3 engine_entrypoint.py learn --generations 1 \
    --population 12 --seed 42 --state /tmp/fix$i >/dev/null; done
sha256sum /tmp/fix1/lineage.jsonl /tmp/fix2/lineage.jsonl \
          /tmp/fix3/lineage.jsonl /tmp/fix4/lineage.jsonl
```

---

## D-2 — `replay()` could not reconstruct a PSO-derived genome

**File:** `evo/lineage.py`
**Severity:** medium — broke the "every genome reconstructable" requirement for
one of the engine's five operators.

**Symptom.** Replaying the lineage records of a 3-generation run raised:

```
ValueError: unknown operator in lineage record: 'pso'
```

Two records in a 48-record run were affected. The `replay` function had branches
for `slot_crossover`, `structural`/`perturb` and `local_search`, but none for
`pso`, even though `GenerationLoop._breed` emits PSO children.

**Fix.** Replay the same call the loop makes — `pso_step(parent, {}, parent,
best, rng)` with `parents=[parent, best]`:

```python
if first == "pso":
    if len(parent_specs) < 2:
        raise ValueError("pso record needs a particle and a global best")
    child, _velocity, _record = operators.pso_step(
        parent_specs[0], {}, parent_specs[0], parent_specs[1], rng
    )
    return child
```

**Evidence after the fix:** replay sweep over the same run — 22 replayable
records, 22 deterministic, 0 errors.

---

## D-3 — Lineage records did not carry the RNG state, so replay could not reproduce the child

**File:** `evo/lineage.py`, `evo/loop.py`
**Severity:** high — this is the defect that made the reproducibility claim
untrue in practice, and it is the reason D-2 was not the whole story.

**Symptom.** After fixing D-2, replay ran without error but produced the **wrong
genome**. Comparing replay output against the recorded checkpoint:

```
replay == recorded child : 2
replay != recorded child : 3
```

**Cause.** `replay` started from a fresh `random.Random(seed)`, but the loop's
RNG had already consumed draws before the operator ran (the `roll` for operator
selection, the `choice` of parents). Replaying from position zero therefore
reproduced a *different* child. The record carried the seed but not the stream
position, so the child was not reconstructable from the record alone.

**Fix.** Capture the RNG state immediately before each operator runs, store it in
the lineage record, and restore it on replay. The state is serialised as plain
JSON — no `pickle`, no code execution:

```python
def _encode_state(state):
    version, internal, gauss = state
    return {"version": version, "internal": list(internal), "gauss": gauss}

def _decode_state(encoded):
    return (encoded["version"], tuple(encoded["internal"]), encoded["gauss"])
```

`_breed` and the seed path now record `rng_state=_encode_state(self.rng.getstate())`
taken **before** the operator call; `replay` calls `rng.setstate(...)` before
replaying. Elites are also made reconstructable: the elite's source genome id is
recorded as its parent, and `replay` returns that parent unchanged (an elite is
carried forward, not bred).

**Evidence after the fix:** every checkpointed, bred genome in a 3-generation run
replays to its recorded child byte-for-byte — asserted by
`tests/test_quant_fixes.py::TestLineageReplayReproducesChild::test_every_bred_genome_replays_to_its_recorded_child`.

**Reproduce:**
```bash
cd genetic_algo
env -u PYTHONPATH python3 -m pytest tests/test_quant_fixes.py -v
```

---

## What was NOT changed

- `security/policy_constants.py` — the signed literals are untouched.
- `desk_config.json` — the declaration is untouched.
- `security/loader.py`, `evo/validate.py` — the frozen-block validation path is
  untouched; the 5/5 tamper refusals still hold (`TEST_RECORD.md` §4).
- Cost floors (10/5 bps), the veto set, the composite weights, the approval line,
  and the single-write-target rule are all unchanged.

The three fixes are confined to the reproducibility path. They make the engine
do what it already claimed to do; they do not change what it is allowed to do.

---

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized
investment advice. This analysis is for informational purposes only and does not
constitute investment advice or recommendations. Consult a licensed financial
advisor before making investment decisions.
