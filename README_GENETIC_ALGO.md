# Genetic Algo

A production-ready genetic algorithm engine that **learns from failure**. It breeds
candidate strategies, scores them against a veto set, remembers what failed and why,
and carries that memory into the next run instead of restarting from zero.

**Non-custodial and non-executing.** Paper and shadow mode only. No key material, no
signing, no order routing. The engine writes to exactly one table — the genome
registry — and it cannot change a risk limit, sign a transaction, move funds, or
promote itself.

---

## Requirement → file map

| # | Requirement | Where it lives |
|---|---|---|
| **a** | **Learning loop** — improve from its own losses, failed strategies and observed market environments; retain memory across runs; build new strategies from what it learned | `learning/loop.py` (ties the three memories to the generation loop) · `learning/loss_memory.py` (every vetoed genome, keyed by structural signature + veto) · `learning/env_memory.py` (regime fingerprints and per-regime outcomes) · `learning/curriculum.py` (bounded search adjustments derived from failures) |
| **b** | **Original feature set preserved** | genetic algorithm → `genetic_algorithm_reviewed.py` · local search → `genetic_algorithm_reviewed.py:local_search_function` + `evo/operators.py:local_search` · particle swarm → `genetic_algorithm_reviewed.py:pso_function` + `evo/operators.py:pso_step` · evolutionary memory → `genetic_algorithm_evolutionary_memory.py` + `learning/` · structural evolution → `hybrid.py` + `evo/operators.py` (slot crossover, structural mutation) · regime-aware shadow mode → `shadow.py` + `market_regime_adaptation.py` |
| **c** | **Self-backtesting** — run its own backtests on candidates before surfacing them, using the desk's walk-forward and holdout discipline and the cost floors | `selfbacktest/walkforward.py` (`Windows.split`, `SelfBacktester.walk_forward`, `spend_holdout`) · cost floors enforced at the boundary via `bt/costs.py:check_costs` · holdout lock via `memory.py:ResearchStore.reserve_holdout` |
| **d** | **Live learning inputs** — watch the desk's actual trades, log them, attribute outcomes, feed results into the next generation | `live/journal.py` (append-only, idempotent on `trade_id`) · `live/attribution.py` (`attribute`, `compare_to_backtest`, `losing_regimes`) · wired into the packet by `engine_entrypoint.py:GeneticAlgo.ingest_trades` |
| **e** | **Proposal output** — concrete candidate strategies and concrete parameter adjustments, each with evidence, addressed to HEAD OF DESK | `proposals/packet.py` (`new_strategy_proposal`, `parameter_adjustment_proposal`, `retire_proposal`, `build_packet`) · emitted as `state/proposals/packet-gen-<n>.json` and `.md` |
| **f** | **Transparency obligation** — every proposal includes the tests it ran and their results | `proposals/packet.py:_require_tests` — **structurally enforced**: `build_packet` raises `ProposalError` on any proposal with an empty or malformed test list. A proposal without tests cannot be emitted. |

Supporting layers:

| Layer | Files |
|---|---|
| Genome as data, fail-closed loading | `evo/loader.py`, `evo/validate.py`, `security/loader.py` |
| Mutation / crossover with bounds in code | `evo/operators.py` |
| Vetoes first, then the weighted composite | `evo/fitness.py` |
| Monte Carlo resampler (the desk's missing robustness input) | `evo/montecarlo.py` |
| Generations, elitism, checkpoints, kill switch | `evo/loop.py` |
| Lineage and reproducibility | `evo/lineage.py` |
| Per-generation reports with a lineage table | `evo/report.py` → `state/reports/gen-<n>.md` |
| Sealed, owner-signed policy | `security/policy_constants.py`, `desk.py` |
| Integration entrypoint | `engine_entrypoint.py` |

---

## The frozen wall

The mutating layer can never breed its way past a risk limit. Three mechanisms,
each closing a specific audit finding:

1. **The policy is literals, not config.** `security/policy_constants.py` holds the
   signed values as code constants. `desk_config.json` is a *declaration* that must
   agree with them; disagreement raises `ConfigDisagrees` naming the key. A config
   edit cannot widen a limit. *(closes SECURITY F-03)*
2. **There is no swappable policy global.** No `_SNAPSHOT`, no `FROZEN_POLICY` dict.
   `frozen_policy()` rebuilds the block from literals on every call, so rebinding a
   module attribute changes nothing that is enforced. *(closes BACKTEST defect (h)
   and SECURITY F-01)*
3. **A digest pin.** `POLICY_DIGEST` is verified at import and on every validation,
   so a tampered copy of the policy file is detected rather than trusted.
   *(closes SECURITY F-02)*

The hard ceiling is checked **before** exact match, so a value above the ceiling is
refused as `frozen_ceiling_exceeded` naming the key — the branch is reachable, not
dead code. *(closes SECURITY F-04)* The approval-related frozen keys
(`requires_signature_for`, `pre_approved_exception`, `emergency_dump_max_size`) are
preserved and enforced. *(closes SECURITY F-05)* The simulator enforces the frozen
`max_position_pct` rather than a hardcoded 20%. *(closes SECURITY F-09)*

Verified refusals:

```
max_position_pct         REFUSED  [frozen_ceiling_exceeded] max_position_pct
max_daily_loss_pct       REFUSED  [frozen_ceiling_exceeded] max_daily_loss_pct
mode                     REFUSED  [frozen_block_exact_match] mode
agents_hold_keys         REFUSED  [frozen_block_exact_match] agents_hold_keys
requires_signature_for   REFUSED  [frozen_block_exact_match] requires_signature_for
```

---

## Fitness: two roles, not one number

- **Primary gate — `days_without_a_rug`.** Pass/fail. A genome ever exposed to a rug
  is discarded regardless of returns. A missing episode series is a refusal, not a
  pass: absence of evidence is not evidence of absence.
- **Ranking metric — the risk-adjusted composite.** Deflated Sharpe, win rate, cost
  realism, robustness, simplicity. Weights are read from the signed config on every
  call. Computed **only for veto survivors**; ranking a vetoed genome would invite
  exactly the "great returns, terrible risk" mistake the veto set exists to prevent.

The **veto rate is reported every generation**. A run where most children are vetoed
is a run searching in the wrong space, not a run that is working well.

---

## Usage

```bash
cd genetic_algo

python3 engine_entrypoint.py status                      # what the engine is, what it learned
python3 engine_entrypoint.py learn --generations 3 --population 16
python3 engine_entrypoint.py propose                     # build a HEAD OF DESK packet
python3 engine_entrypoint.py shadow                      # one regime-aware shadow step
python3 -m pytest tests -q                               # 55 passed, 20 subtests
```

Outputs land in `state/`: `genome_registry.json` (the only write target),
`lineage.jsonl`, `reports/gen-<n>.md`, `proposals/packet-gen-<n>.{json,md}`,
`learning/` (the three memories), `checkpoints/`.

---

## Evidence record

- **Test suite:** `55 passed, 20 subtests passed` — includes the tampered-frozen-block
  rejection test, the rebind attack, the digest-pin test, the config-disagreement
  test, and the simulator-ceiling test.
- **Determinism:** two runs at seed 42 produce identical best-three sets and identical
  veto rates. Same seed, same parents, same operators → byte-identical offspring.
- **Learning demonstrated:** veto rate falls across generations (0.75 → 0.5625 →
  0.375 in a 3-generation run) as the loss memory and curriculum steer the search.
- **Upstream BACKTEST verification:** 7 of 8 repairs held; defect (h) — the
  `desk._SNAPSHOT` rebind — is now closed by the sealed policy layer above.
- **Upstream SECURITY audit:** F-01, F-02, F-03, F-04, F-05, F-09 closed; the
  standing custody VETO on real funds is unchanged and untouched by this work.

**What this does not establish:** anything about market performance. The archive
ships no market data, so every number exercises the instrument, not a market.
`is_measurement` is `false` on every packet. The cost floors (10/5 bps) are
placeholders pending the human's ratification. Nothing is deployed, funded, or
trading.

---

## Hard constraints honoured

1. No agent holds a private key, seed phrase, or signing credential.
2. No seed phrase or private key appears in any file, log, or page.
3. Wallet connections are approved by hand, by the human, every time.
4. The signer is an isolated component; no code path reaches it except through a
   human-approved request.
5. Testnet or paper mode first. Nothing reaches mainnet without the human's written
   approval.
6. The mutating layer cannot change a risk limit, sign a transaction, move funds, or
   promote itself. It writes to exactly one table.
7. The human is the only approver for anything that touches a wallet.
8. This is software. It does not trade, it does not give trading advice, and it is
   never described as profitable.

---

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized
investment advice. This analysis is for informational purposes only and does not
constitute investment advice or recommendations. Consult a licensed financial
advisor before making investment decisions.
