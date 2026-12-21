# Genetic Algo — what it is, what it does, and how you use it

*Written to be read without having followed any of the workstream.*

---

## What this thing is

A **strategy breeding engine**. It holds a population of trading strategies,
each one written down as a small block of numbers and choices (a "genome"),
scores them against historical price data, keeps the best, and breeds the next
generation from them. It runs offline, on your machine, and it never touches a
wallet.

It is not a trading bot. It does not connect to an exchange, it does not hold
keys, and it cannot place an order. It produces **candidates** and a **packet**
that a human reads and signs or rejects.

## What it does, in one paragraph

You give it price history. It generates a few hundred strategy genomes, throws
away the ones that break a rule (too few trades, too much drawdown, costs that
eat the returns, a strategy that only works in the sample it was tuned on), and
breeds the survivors. Every genome is reconstructable from its seed and its
parents, so any result can be replayed exactly. At the end of a run you get a
report: which genomes survived, why the others died, and a lineage table
showing what bred what.

## How you use it

```bash
# 1. Run one generation over a population
python engine_entrypoint.py learn --generations 3 --population 24 --seed 42

# 2. Read the report
cat reports/gen-3.md

# 3. If a genome survives every gate, build the promotion packet
python engine_entrypoint.py packet --genome g-xxxxxxxx
```

The packet says `auto_promote: false` and `decision_required: "HEAD OF DESK"`.
Nothing moves until you sign it.

---

## The honest answer to "is this worth anything?"

**Not yet demonstrated. Here is exactly where it stands.**

### What genuinely works

| Thing | Status | Evidence |
|---|---|---|
| Genome loading and validation | **Works** | 77 tests pass; a tampered frozen key is refused by name, 5/5 |
| The frozen wall | **Works** | The engine cannot write a risk limit; the loader refuses before scoring |
| Determinism | **Works** | Same seed → byte-identical offspring across separate processes |
| Lineage replay | **Works** | Every bred genome reconstructs from its recorded seed and operators |
| The veto set | **Works** | 14 vetoes, each one blocks regardless of returns |
| Cost floor | **Works** | A genome cannot be scored at zero cost |
| Point-in-time universe | **Works (new)** | 15/16 quarterly snapshots pass the survivorship gate with delisted pairs included |
| A signal family that trades | **Works (new)** | `vol_break` fires on 11 of 12 sampled genomes; `bounce` fired on 0 |

### What is measured, and what the measurement says

On real Binance Vision 1h bars, 3,000 bars per symbol, fee 10 bps + slippage
5 bps, 2× cost stress:

| Symbol | Genomes that traded | Out-of-sample trades | Return | Under 2× costs | Verdict |
|---|---|---|---|---|---|
| BTCUSDT | 11 / 12 | **2** | +0.126% | +0.105% | `INSUFFICIENT_EVIDENCE` |
| ETHUSDT | 11 / 12 | **1** | +0.044% | +0.032% | `INSUFFICIENT_EVIDENCE` |

**Read that table carefully.** The new family *does* enter the market — that
was the blocker and it is fixed. But it enters **1–2 times in 3,000 bars**.
The gate requires 100 trades before it will call a result evidence. So the
honest verdict is not "it works" and not "it failed" — it is **"it trades, but
not often enough to measure."**

The returns are positive and survive doubled costs, which is mildly
encouraging. They are also **+0.1% over 3,000 hours**, which is noise. Do not
read anything into it.

### What is still unverified

- **Market performance.** No genome has passed the full gate stack. Nothing
  here says the engine can find an edge.
- **The GA search itself.** The full `hybrid.run_hybrid` search (GA + PSO +
  local search) is too slow to finish inside a bounded run at realistic bar
  counts — each evaluation is an O(n²) Python simulation. The numbers above
  come from a **census** of the genome space, not from the optimiser. A census
  proves the space *can* trade; it does not prove the optimiser finds the best
  point in it. **This is the single biggest gap.**
- **Cost floors and composite weights** are enforced but still placeholders
  pending your ratification.
- **`satellite` and `sitting`** remain untested against a market. They need
  data that klines do not contain (see `FEEDS.md`).

### What is blocked, and why

1. **Trade frequency.** `vol_break` is too selective. It needs either a lower
   breakout threshold, a shorter consolidation window, or a universe of many
   symbols rather than two. This is a tuning problem, not a design problem —
   and it is the next thing to fix.
2. **The optimiser has never actually run to completion on real data.** Until
   it does, "the engine can search" is a claim about code, not about results.
3. **The paid feeds.** `satellite` and `sitting` need order-book and
   wallet-flow data. Cheapest honest route is roughly **$4,200–$5,000/year**
   (Tardis.dev for L2, Dune for wallet flows). That is your decision, not the
   engine's.

---

## Is this a tangible benefit or a run-on-end task?

**Right now: it is a well-built machine that has not yet produced a result.**

The tangible part is real and it is not the returns:

- The **frozen wall** is a genuine safety property. A strategy that breeds
  itself cannot breed past a risk limit, and that is enforced in code and
  tested, not asserted.
- The **reproducibility** is real. Any genome can be rebuilt from its seed.
  Most research code cannot do this, and it is why most research code cannot
  be trusted.
- The **veto set** is real. It rejects strategies for the right reasons and
  reports the veto rate honestly, including when the rate is bad.

The intangible part — "does it find a strategy that makes money" — is
**not demonstrated**. It would be overselling to say otherwise.

**What would demonstrate it:** get `vol_break` to 100+ out-of-sample trades on
a broad universe (50+ symbols, not 2), run the full GA search to completion,
and see whether any genome clears all 14 vetoes. That is a concrete,
achievable next step. If it clears, you have a candidate worth a human review.
If it does not, you have learned that this genome space does not contain an
edge — which is also a real answer, and cheaper to learn here than with money.

---

*Nothing is deployed, funded, or trading. No key material, signing, or order
routing is involved. The engine writes to exactly one table and cannot promote
itself.*

**DISCLAIMER:** As an AI Agent, I cannot provide legally protected, personalized
investment advice. This analysis is for informational purposes only and does not
constitute investment advice or recommendations. Consult a licensed financial
advisor before making investment decisions.
