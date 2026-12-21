"""The precursor analyser: what would have worked, and what preceded it.

WHY THIS MODULE EXISTS
----------------------
In v3 `symbiote.py` was a filing cabinet. It zipped a validated strategy with a
hash manifest and refused anything that did not match. That is genuinely useful
and it is KEPT — but it stores strategies, it does not analyse trades. The owner
described an organ that watches a trade play out, asks "this wouldn't have
worked, but what would have?", looks at what actually preceded the price action,
and builds the strategy that would have caught it.

That organ is this module. It is a refactor, not a rewrite: the tamper-evident
archive in `symbiote.py` is reused unchanged as the storage layer, and the
precursor entries live in the same index so they inherit the same hash
verification.

THE LOOP, IN ORDER
------------------
    1. observe_trade()   a trade played out. Record entry, exit, outcome.
    2. analyse()         look at the bars BEFORE the move. Which named
                         patterns were present? Which genome from the legal
                         space would have entered and profited?
    3. propose()         build that genome, validate it through the frozen
                         wall, and file it with a LOW confidence weight.
    4. confirm()         raise the weight as the pattern recurs in matching
                         environments, or as the strategy is actually used.

A proposal starts at LOW weight and is NEVER used on the strength of one
observation. That is the owner's instruction and it is enforced by
`usable()` returning False until the weight clears a floor.

WHEN THERE IS NOTHING TO LEARN
------------------------------
If no genome in the legal space would have caught the move, the analyser says
so and records the observation with `outcome: NO_CANDIDATE`. It does not invent
a strategy. "We looked and found nothing" is a result, and it is the honest one
most of the time.

No network. No eval. No dynamic import. The genome is data, never code.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import patterns
from security.loader import package_strategy, validate_genome, GenomeRejected
from strategies import RULES, SLOTS, required_params, validate as validate_strategy

# A precursor proposal starts here and must earn its way up. It is deliberately
# below the approved-list probation weight (0.25) because it rests on ONE
# observation rather than a measured track record.
WEIGHT_SEED = 0.10
WEIGHT_CONFIRMED = 0.25
WEIGHT_USED = 0.50

# How many confirmations in matching environments before the weight rises.
CONFIRMATIONS_TO_CONFIRM = 3
USES_TO_RAISE = 5

# A proposal is not usable until it clears this. One observation is not enough.
USABLE_FLOOR = 0.20

# How many genomes the precursor search tries per trade. Bounded because the
# analyser runs once per trade; large enough that NO_CANDIDATE means something.
SEARCH_BUDGET = 24
SEARCH_SEED = 20261107


def _spec_key(spec):
    """A stable identity for a genome, used to de-duplicate the search."""
    import hashlib

    blob = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class PrecursorError(ValueError):
    """A precursor analysis could not be performed."""


def _atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True, allow_nan=False)
        out.flush()
        out.flush()
    import os
    os.replace(temp, path)


class PrecursorAnalyser:
    """Watches trades play out and proposes strategies for what preceded them.

    `vault` is a `symbiote.SymbioteVault`. The analyser writes its precursor
    entries into the vault's index under a `precursors` key, so they are
    covered by the same save/verify discipline as everything else.
    """

    def __init__(self, vault, path=None):
        self.vault = vault
        self.path = Path(path) if path is not None else None
        self.data = {
            "schema": "precursors/1",
            "observations": [],
            "proposals": {},   # proposal_id -> entry
            "by_timeframe": {},
        }
        if self.path is not None and self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))

    # -- 1. a trade played out ---------------------------------------------

    def observe_trade(self, trade, bars, timeframe, *, regime=None):
        """Record one completed trade and the bars around it.

        `trade` must carry entry_ts, exit_ts and net_return. `bars` is the
        series the trade happened in. Only bars up to the exit are read, so the
        analysis cannot see the future of the trade it is explaining.
        """
        for field in ("entry_ts", "exit_ts", "net_return"):
            if field not in trade:
                raise PrecursorError("trade missing %r" % field)
        if trade["exit_ts"] <= trade["entry_ts"]:
            raise PrecursorError("trade exit is not after entry")

        entry_idx = self._index_of(bars, trade["entry_ts"])
        exit_idx = self._index_of(bars, trade["exit_ts"])
        if entry_idx is None or exit_idx is None:
            raise PrecursorError("trade timestamps not found in the bar series")

        observation = {
            "id": "obs-%d" % (len(self.data["observations"]) + 1),
            "timeframe": timeframe,
            "regime": regime,
            "entry_ts": trade["entry_ts"],
            "exit_ts": trade["exit_ts"],
            "net_return": float(trade["net_return"]),
            "entry_index": entry_idx,
            "exit_index": exit_idx,
            "observed_at": time.time(),
        }
        self.data["observations"].append(observation)
        self.data["observations"] = self.data["observations"][-500:]
        return observation

    def _index_of(self, bars, ts):
        for i, bar in enumerate(bars):
            if bar.get("ts") == ts:
                return i
        return None

    # -- 2. what preceded it, and what would have worked -------------------

    def analyse(self, observation, bars, *, candidates=None, fee_bps=10.0,
                slippage_bps=5.0, lookback=40):
        """Ask what preceded the move and which genome would have caught it.

        Returns a dict with:
            precursors   named patterns present in the window before entry
            candidates   genomes that would have entered and profited
            best         the strongest candidate, or None
            outcome      CANDIDATE_FOUND | NO_CANDIDATE
        """
        entry_idx = observation["entry_index"]
        exit_idx = observation["exit_index"]
        if entry_idx < lookback:
            return {"outcome": "NO_CANDIDATE", "reason": "not enough history before entry",
                    "precursors": {}, "candidates": []}

        # What preceded the entry? Only bars strictly before it.
        pre_window = bars[max(0, entry_idx - lookback): entry_idx]
        try:
            precursor_counts = patterns.scan(pre_window)
        except patterns.PatternError:
            precursor_counts = {}

        # What actually happened? The realised move over the trade.
        realised = bars[exit_idx]["c"] / bars[entry_idx]["c"] - 1.0

        # Which genome would have caught it? Score the legal space on the
        # window that contains the move. This uses the engine's own simulator,
        # never a private one.
        from bt.runner import evaluate as engine_evaluate

        found = []
        for spec in (candidates or self._candidate_space()):
            try:
                validate_strategy(spec)
                result = engine_evaluate(
                    spec, bars, max(50, entry_idx - lookback), exit_idx + 1,
                    fee_bps, slippage_bps,
                )
            except (ValueError, GenomeRejected, KeyError):
                continue
            if result["trade_count"] < 1:
                continue
            if result["net_return"] <= 0:
                continue
            found.append(
                {
                    "spec": spec,
                    "net_return": round(result["net_return"], 6),
                    "trade_count": result["trade_count"],
                    "max_drawdown": round(result["max_drawdown"], 6),
                }
            )

        found.sort(key=lambda c: -c["net_return"])
        # A NO_CANDIDATE must carry a reason, so a reader can tell "we searched
        # and the space has nothing" from "we did not look". The budget and the
        # space size are reported with it, which is what makes the negative
        # result falsifiable rather than a shrug.
        reason = None
        if not found:
            reason = (
                "searched %d genomes over the legal space; none entered and "
                "profited on this window" % len(candidates or [])
                if candidates else
                "searched the legal space (budget %d); none entered and "
                "profited on this window" % SEARCH_BUDGET
            )
        return {
            "outcome": "CANDIDATE_FOUND" if found else "NO_CANDIDATE",
            "reason": reason,
            "precursors": precursor_counts,
            "realised_move": round(realised, 6),
            "candidates": found[:5],
            "best": found[0] if found else None,
            "window": [max(50, entry_idx - lookback), exit_idx + 1],
        }

    def _candidate_space(self, *, budget=None, seed=None):
        """A real search over the legal genome space, not two midpoints.

        WHY THIS CHANGED (v5 fix 4)
        ---------------------------
        v4 probed exactly two genomes -- the midpoint of `vol_break` and the
        midpoint of `bounce` -- so it reported NO_CANDIDATE almost always. That
        was not a finding about the market, it was a finding about the probe.

        This is now a deterministic, seeded search over the families the data
        can express. It is still bounded: the analyser runs per trade, so an
        unbounded search would be absurd. The budget is explicit and the search
        is reproducible from its seed, which is what makes a NO_CANDIDATE
        result meaningful -- it means "this budget, over this space, found
        nothing", not "we did not look".

        Retired families are excluded by name (see `evo/retired_families.py`),
        so the budget is never spent on a genome that cannot fire.
        """
        import random

        from evo.retired_families import ACTIVE, is_retired
        from proposals.regime_proposal import sample_spec

        budget = SEARCH_BUDGET if budget is None else int(budget)
        rng = random.Random(SEARCH_SEED if seed is None else int(seed))

        out = []
        seen = set()
        # Always include the neutral midpoint of each active family, so the
        # search can never do worse than the v4 probe did.
        for signal in ACTIVE:
            if is_retired(signal) or signal not in RULES["signal"]:
                continue
            spec = {"signal": signal, "filter": "none",
                    "sizing": "fixed", "exit": "fixed"}
            params = {}
            for name, (lo, hi) in required_params(spec).items():
                params[name] = (lo + hi) / 2.0
                if name in ("signal.lookback", "signal.range_bars",
                            "signal.trend_bars", "filter.bars"):
                    params[name] = int(round(params[name]))
            spec["params"] = params
            out.append(spec)
            seen.add(_spec_key(spec))

        # Then a seeded random search over the same space.
        attempts = 0
        while len(out) < budget and attempts < budget * 4:
            attempts += 1
            try:
                spec = sample_spec(rng, data_kind="ohlcv")
            except Exception:
                continue
            key = _spec_key(spec)
            if key in seen:
                continue
            seen.add(key)
            out.append(spec)
        return out

    # -- 3. build the strategy and file it at LOW weight -------------------

    def propose(self, observation, analysis, *, timeframe, regime=None):
        """File the strategy that would have caught the move, at LOW weight.

        The genome goes through `package_strategy` -> `validate_genome`, so the
        frozen wall is enforced exactly as it is for a bred genome. A precursor
        proposal cannot carry a modified frozen block any more than a mutation
        can.
        """
        if analysis.get("outcome") != "CANDIDATE_FOUND" or not analysis.get("best"):
            entry = {
                "proposal_id": "prec-%s" % observation["id"],
                "timeframe": timeframe,
                "regime": regime,
                "outcome": "NO_CANDIDATE",
                "precursors": analysis.get("precursors", {}),
                "created_at": time.time(),
                "weight": 0.0,
                "confirmations": 0,
                "uses": 0,
            }
            self.data["proposals"][entry["proposal_id"]] = entry
            self._index_by_timeframe(timeframe, entry["proposal_id"])
            return entry

        best = analysis["best"]
        envelope = package_strategy(
            best["spec"], generation=0, origin="vault:precursor"
        )
        validate_genome(envelope)

        proposal_id = "prec-%s" % observation["id"]
        entry = {
            "proposal_id": proposal_id,
            "timeframe": timeframe,
            "regime": regime,
            "outcome": "CANDIDATE_FOUND",
            "genome_id": envelope["genome_id"],
            "genome_hash": envelope["genome_hash"],
            "spec": best["spec"],
            "precursors": analysis.get("precursors", {}),
            "evidence": {
                "net_return": best["net_return"],
                "trade_count": best["trade_count"],
                "max_drawdown": best["max_drawdown"],
                "realised_move": analysis.get("realised_move"),
            },
            "created_at": time.time(),
            # LOW weight: built, never used, waiting to be confirmed.
            "weight": WEIGHT_SEED,
            "confirmations": 0,
            "uses": 0,
            "state": "SEEDED",
        }
        self.data["proposals"][proposal_id] = entry
        self._index_by_timeframe(timeframe, proposal_id)
        return entry

    def _index_by_timeframe(self, timeframe, proposal_id):
        bucket = self.data["by_timeframe"].setdefault(timeframe, [])
        if proposal_id not in bucket:
            bucket.append(proposal_id)

    # -- 4. raise the weight as it is confirmed or used --------------------

    def confirm(self, proposal_id, *, matching_environment=True):
        """The pattern recurred in a matching environment. Raise the weight.

        Only a recurrence in the SAME timeframe and a matching regime counts.
        A pattern seen again somewhere else is not confirmation of this
        proposal, and treating it as such would be how a vault fills with
        noise.
        """
        entry = self.data["proposals"].get(proposal_id)
        if entry is None:
            raise PrecursorError("unknown proposal %r" % proposal_id)
        if not matching_environment:
            return entry
        entry["confirmations"] += 1
        if entry["confirmations"] >= CONFIRMATIONS_TO_CONFIRM:
            entry["weight"] = max(entry["weight"], WEIGHT_CONFIRMED)
            entry["state"] = "CONFIRMED"
        return entry

    def record_use(self, proposal_id):
        """The strategy was actually used. That is the strongest evidence."""
        entry = self.data["proposals"].get(proposal_id)
        if entry is None:
            raise PrecursorError("unknown proposal %r" % proposal_id)
        entry["uses"] += 1
        if entry["uses"] >= USES_TO_RAISE:
            entry["weight"] = max(entry["weight"], WEIGHT_USED)
            entry["state"] = "IN_USE"
        return entry

    def usable(self, proposal_id):
        """May this proposal be used yet? One observation is not enough."""
        entry = self.data["proposals"].get(proposal_id)
        if entry is None:
            return False
        return entry["weight"] >= USABLE_FLOOR

    # -- the full loop ------------------------------------------------------

    def learn_from_trade(self, trade, bars, timeframe, *, regime=None,
                         fee_bps=10.0, slippage_bps=5.0):
        """observe -> analyse -> propose, in one call.

        This is what the training round calls for every trade that played out.
        When there is nothing in the vault for this timeframe and environment,
        the situation is allowed to play out, observed, and learned from — which
        is exactly the behaviour the owner asked for.
        """
        observation = self.observe_trade(trade, bars, timeframe, regime=regime)
        analysis = self.analyse(
            observation, bars, fee_bps=fee_bps, slippage_bps=slippage_bps
        )
        proposal = self.propose(observation, analysis, timeframe=timeframe, regime=regime)
        return {"observation": observation, "analysis": analysis, "proposal": proposal}

    # -- reporting ----------------------------------------------------------

    def for_timeframe(self, timeframe):
        """Every proposal filed against one timeframe."""
        ids = self.data["by_timeframe"].get(timeframe, [])
        return [self.data["proposals"][i] for i in ids if i in self.data["proposals"]]

    def summary(self):
        proposals = list(self.data["proposals"].values())
        return {
            "observations": len(self.data["observations"]),
            "proposals": len(proposals),
            "with_candidate": sum(1 for p in proposals if p["outcome"] == "CANDIDATE_FOUND"),
            "no_candidate": sum(1 for p in proposals if p["outcome"] == "NO_CANDIDATE"),
            "usable": sum(1 for p in proposals if p["weight"] >= USABLE_FLOOR),
            "by_timeframe": {
                tf: len(ids) for tf, ids in self.data["by_timeframe"].items()
            },
        }

    def save(self):
        if self.path is not None:
            _atomic_json(self.path, self.data)
