# SUMMARY.md — what this is, what it does, and how you use it

*Written for someone who has not followed the workstream. No prior context needed.*

---

## What this is

**Genetic Algo** is a piece of research software that **breeds candidate trading
strategies and throws away the ones that break a risk rule.**

It is a *strategy-evolution engine*. You give it a way to score strategies; it
generates hundreds of variations, keeps the ones that survive a strict safety
check, and remembers what failed so the next run starts smarter. It is the part
of the desk that is allowed to *change* — and it is deliberately built so that
the one thing it can never change is a risk limit.

It is **not** a trading bot. It does not connect to an exchange, does not hold
keys, does not sign anything, and does not place orders. It runs on paper and in
shadow mode only. It writes to exactly one place: a genome registry file.

---

## What it does, in plain terms

1. **Breeds.** It starts from a population of candidate strategies ("genomes").
   Each genome is a small set of choices — which signal to watch, which filter,
   how to size, how to exit — plus numbers inside fixed bounds. It creates the
   next generation by mutating, recombining, locally searching and swarming
   (PSO) the survivors.

2. **Scores — vetoes first.** Before any strategy is ranked on how good it
   looks, it must pass a **veto set**. The primary gate is
   `days_without_a_rug`: a strategy ever exposed to a rug is discarded
   regardless of its returns. Other vetoes cover drawdown, sample size,
   survivorship, overfitting (PBO), the red-team gate, and more. **A strategy
   that fails any veto is thrown away, no matter how good its numbers look.**

3. **Ranks the survivors.** Only strategies that pass every veto are ranked, on
   a weighted composite (deflated Sharpe, win rate, cost realism, robustness,
   simplicity). The two roles are kept separate on purpose: the veto set decides
   *whether* a strategy is allowed, the composite decides *which* of the allowed
   ones is best.

4. **Remembers.** Every rejected strategy is stored with the reason it failed.
   The next run reads that memory and steers away from the same dead ends.

5. **Reports.** Each generation writes a report with the population, the veto
   rate, why things were vetoed, and a **lineage table** showing each genome's
   parents and the operators that produced it. Every genome can be reconstructed
   from its record.

6. **Proposes — never promotes.** When it has a candidate, it writes a packet
   addressed to the **HEAD OF DESK**. The packet carries the tests that were run
   and their results; a proposal without tests cannot be emitted at all. The
   engine cannot promote itself. A human signs.

---

## The one rule that matters most

**The engine cannot breed its way past a risk limit.**

The risk limits are not in a config file the engine can edit. They are sealed
constants in code, checked on every load, with a digest pin that detects a
tampered copy. If a genome arrives with an altered risk limit, it is **refused by
name** before it is ever scored — and the refusal names the exact key. This was
tested: five altered keys, five refusals, each naming the key.

The engine also cannot sign a transaction, move funds, or promote itself. It
writes to exactly one table.

---

## How you use it

Everything runs from one entrypoint. From inside the `genetic_algo/` directory:

```bash
# What is this, and what has it learned so far?
python3 engine_entrypoint.py status

# Run the evolution loop. Writes reports, checkpoints and a proposal packet.
python3 engine_entrypoint.py learn --generations 3 --population 16 --seed 42

# Build a HEAD OF DESK packet from the last run.
python3 engine_entrypoint.py propose

# One regime-aware shadow step (paper only).
python3 engine_entrypoint.py shadow

# Run the test suite.
python3 -m pytest tests -q
```

Outputs land in `state/`:

| Path | What it is |
|---|---|
| `state/genome_registry.json` | the engine's **only** write target |
| `state/lineage.jsonl` | every genome's parents, operators and seed |
| `state/reports/gen-<n>.md` | per-generation report with the lineage table |
| `state/proposals/packet-gen-<n>.{json,md}` | the packet for HEAD OF DESK |
| `state/learning/` | the three memories (loss, environment, curriculum) |
| `state/checkpoints/` | survivors, so the next generation can warm-start |

**Requirements:** Python 3.11 and `pytest` (for the tests). No network access, no
API keys, no accounts, no market data needed to run the engine itself.

---

## The honest bottom line

**The engine works. It has not found a strategy.**

It loads, it breeds, it scores, it refuses tampered risk limits, it remembers its
failures, it writes lineage reports, and it produces a packet a human can review.
All of that is tested and verified.

What it has **not** done is find a strategy that makes money. When it was run
against real BTCUSDT and ETHUSDT price data, it produced **no measurable
strategy** — not because it lost money, but because its strategy space could not
express a trade on that data at all. Two of its three signal families need
order-book and wallet-flow data that a price archive does not contain, and the
third is tuned for a different kind of market.

So the blocker is **the strategy space, not the engine**. The measurement
machinery is built and verified; what is missing is a candidate worth measuring.
Fixing that needs either a new signal family that works from price data alone, or
the order-book and wallet-flow feeds the existing families were designed for —
and that second one is a data-purchase decision only you can make.

Nothing is deployed, funded, or trading. No key material exists. No order has
ever been routed.

---

## Where to read more

| File | What it covers |
|---|---|
| `README.md` | the engine's own documentation and requirement map |
| `TEST_RECORD.md` | every test and verification run, with commands and raw output |
| `PATCHES.md` | the three defects found and fixed during packaging |
| `STATUS.md` | what works, what is unverified, what is blocked and why |
| `DEFECT_FIX_REPORT.md` | the eight earlier defect repairs |

---

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized
investment advice. This analysis is for informational purposes only and does not
constitute investment advice or recommendations. Consult a licensed financial
advisor before making investment decisions.
