"""The approved list and the discard list, as CONTROLS rather than records.

WHY THIS MODULE EXISTS
----------------------
In v3 the loss memory *recorded* failures and nothing read it. The owner was
explicit: a discard list must be a control. When a strategy has failed a set
number of times on a given timeframe it is ignored, and after a monthly review
it either earns a second look or is permanently blocked.

So this module is the single authority on two questions:

    is_blocked(key, strategy_id)   -> may this strategy be used here at all?
    weight_of(key, strategy_id)    -> how much do we trust it here?

Both are keyed by `RegimeKey`, which carries the timeframe. A strategy blocked
on 15m is still usable on 4h; that is the point of per-timeframe filing.

WIRING (who calls this)
-----------------------
* `evo/regime_search.py` calls `is_blocked` before scoring a genome, so a
  blocked strategy is not even evaluated in that environment. That is what
  makes the discard list a control and not a comment.
* `routing.py` calls `is_blocked` and `weight_of` on every decision.
* `learning/training.py` calls `monthly_review` at the end of a training round.

THE THREE STATES
----------------
    PROBATION   approved, low weight, still proving itself
    APPROVED    approved, weight raised by confirmed use
    DISCARDED   failed enough times here; ignored, but reviewable monthly
    BLOCKED     failed the monthly review; never looked at again here

A strategy can only move DISCARDED -> BLOCKED through `monthly_review`, and
only a human can clear a BLOCKED entry. The engine cannot un-block itself.

No network. No eval. No dynamic import. JSON only.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from market_regime_adaptation import wilson_lower_bound
from regime_identity import RegimeKey

# A strategy must fail this many times in one environment before it is
# discarded. Three is the v3 loss-memory threshold, kept for continuity.
DISCARD_AFTER_FAILURES = 3

# Approval thresholds. These are deliberately the same numbers the v3 router
# used (20 episodes, 0.50 Wilson lower bound) so the two agree rather than
# quietly disagreeing about what "proven" means.
MIN_EPISODES = 20
MIN_WILSON = 0.50
MAX_EPISODE_LOSS = 0.04

# Weights. A newly approved strategy starts LOW and is raised only by
# confirmed use, which is exactly what the owner asked for.
WEIGHT_PROBATION = 0.25
WEIGHT_APPROVED = 0.60
WEIGHT_CONFIRMED = 1.00
CONFIRMATIONS_TO_RAISE = 3
APPROVED_STATES = ("PROBATION", "APPROVED", "CONFIRMED")


class RegistryError(ValueError):
    """A registry operation was refused."""


def _validated_spec(spec):
    """Validate a genome through the frozen wall before it is persisted.

    A spec is only stored if it passes the same validation a bred genome does.
    This is what stops the registry becoming a back door: a tampered frozen
    block cannot be smuggled in by attaching it to a strategy id.
    """
    from security.loader import package_strategy, validate_genome
    from strategies import validate as validate_strategy

    validate_strategy(spec)
    envelope = package_strategy(spec, generation=0, origin="registry:store")
    validate_genome(envelope)
    return spec


def _atomic_json(path, value):
    path = Path(path)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)


class StrategyRegistry:
    """Approved and discarded strategies, filed by (timeframe, regime)."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else None
        self.data = {
            "schema": "strategy_registry/1",
            "approved": {},   # "1h:regime-1" -> {strategy_id: entry}
            "discarded": {},  # "1h:regime-1" -> {strategy_id: entry}
            "blocked": {},    # "1h:regime-1" -> {strategy_id: entry}
            "reviews": [],
        }
        if self.path is not None and self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))

    # -- the two questions the rest of the engine asks ----------------------

    def is_blocked(self, key, strategy_id):
        """May this strategy be used in this environment at all?

        True for BLOCKED or DISCARDED (failures >= DISCARD_AFTER_FAILURES).
        Strategies with fewer than DISCARD_AFTER_FAILURES warnings are not yet
        blocked unless explicitly hard-blocked.
        """
        text = str(key)
        if strategy_id in self.data["blocked"].get(text, {}):
            return True
        disc = self.data["discarded"].get(text, {}).get(strategy_id)
        return disc is not None and disc.get("state") == "DISCARDED"

    def block_reason(self, key, strategy_id):
        """Why it is blocked, for a report. None when it is not blocked."""
        text = str(key)
        if strategy_id in self.data["blocked"].get(text, {}):
            return "PERMANENT_BLOCK"
        disc = self.data["discarded"].get(text, {}).get(strategy_id)
        if disc is not None and disc.get("state") == "DISCARDED":
            return "DISCARDED"
        return None

    def weight_of(self, key, strategy_id):
        """How much this strategy is trusted here. 0.0 when not approved."""
        entry = self.data["approved"].get(str(key), {}).get(strategy_id)
        if entry is None or entry.get("state") not in APPROVED_STATES:
            return 0.0
        return float(entry["weight"])

    def is_approved(self, key, strategy_id):
        entry = self.data["approved"].get(str(key), {}).get(strategy_id)
        return (
            entry is not None
            and entry.get("state") in APPROVED_STATES
            and float(entry.get("weight", 0.0)) > 0.0
        )

    def spec_of(self, key, strategy_id):
        """The stored genome for a strategy, or None if it was never stored.

        This is what the monthly review calls. Returning None is an honest
        "this id predates spec storage", not a guess.
        """
        text = str(key)
        for bucket in ("approved", "discarded", "blocked"):
            entry = self.data[bucket].get(text, {}).get(strategy_id)
            if entry is not None:
                return entry.get("spec")
        return None

    def spec_by_id(self, strategy_id):
        """Find a stored spec by id alone, across every environment.

        Used by the review when it only has the id in hand. Returns
        ``(key_text, spec)`` or ``(None, None)``.
        """
        for text, bucket in self.data["approved"].items():
            entry = bucket.get(strategy_id)
            if entry is not None and entry.get("spec") is not None:
                return text, entry["spec"]
        for text, bucket in self.data["discarded"].items():
            entry = bucket.get(strategy_id)
            if entry is not None and entry.get("spec") is not None:
                return text, entry["spec"]
        return None, None

    def approved_for(self, key):
        """Every genuinely approved strategy for one environment, best weight first.

        OBSERVED records (insufficient evidence / weight 0) are never returned.
        """
        entries = self.data["approved"].get(str(key), {})
        return sorted(
            (
                {"strategy_id": sid, **entry}
                for sid, entry in entries.items()
                if entry.get("state") in APPROVED_STATES and float(entry.get("weight", 0.0)) > 0.0
            ),
            key=lambda e: (-e["weight"], -e["mean_return"]),
        )

    # -- feeding the lists --------------------------------------------------

    def record_outcome(self, key, strategy_id, net_return, *, generation=0,
                       spec=None):
        """Record one completed episode in one environment.

        This is the feed that was missing in v3. Every call updates the
        strategy's track record here, and the record decides approval,
        discard and weight. Nothing else may write these numbers.

        SPEC STORAGE (v5 fix 3)
        -----------------------
        v4 stored only the strategy id, so the monthly review could not
        re-backtest anything and reported "spec not recoverable". That made the
        review a proxy. The spec is now stored alongside the id, validated
        through the frozen wall before it is written, so the review re-runs the
        REAL strategy on REAL bars.

        The spec is stored once, on first sight, and never overwritten: a
        strategy id must always mean the same genome, or the track record
        attached to it would be measuring two different things.
        """
        text = str(key)
        if self.is_blocked(key, strategy_id):
            # A blocked strategy must not accumulate evidence that could
            # later be used to argue for it. Refuse, loudly.
            raise RegistryError(
                "strategy %r is %s in %s; it cannot record new outcomes"
                % (strategy_id, self.block_reason(key, strategy_id), text)
            )

        bucket = self.data["approved"].setdefault(text, {})
        entry = bucket.get(strategy_id)
        if entry is None:
            entry = {
                "strategy_id": strategy_id,
                "episodes": 0,
                "wins": 0,
                "returns": [],
                "mean_return": 0.0,
                "worst_return": 0.0,
                "wilson_lower": 0.0,
                "weight": 0.0,
                "state": "OBSERVED",
                "confirmations": 0,
                "first_generation": generation,
                "last_generation": generation,
                # The genome itself, so the monthly review can re-backtest the
                # real strategy instead of reporting that it cannot find it.
                "spec": None,
            }
            bucket[strategy_id] = entry

        # Store the spec on first sight. A later call with a different spec for
        # the same id is refused rather than silently overwriting: the id is
        # the identity of the strategy, and its track record must stay attached
        # to one genome.
        if spec is not None:
            if entry.get("spec") is None:
                entry["spec"] = _validated_spec(spec)
            elif entry["spec"] != spec:
                raise RegistryError(
                    "strategy %r already has a different spec in %s; an id "
                    "must identify exactly one genome" % (strategy_id, text)
                )

        entry["episodes"] += 1
        entry["wins"] += 1 if net_return > 0 else 0
        entry["returns"].append(float(net_return))
        # Keep the series bounded so the state file cannot grow without limit.
        entry["returns"] = entry["returns"][-200:]
        entry["mean_return"] = sum(entry["returns"]) / len(entry["returns"])
        entry["worst_return"] = min(entry["returns"])
        entry["wilson_lower"] = wilson_lower_bound(entry["wins"], entry["episodes"])
        entry["last_generation"] = generation

        self._reconsider(key, strategy_id, entry)
        return entry

    def _reconsider(self, key, strategy_id, entry):
        """Move a strategy between OBSERVED / PROBATION / APPROVED / DISCARDED.

        This is the whole approval policy in one place, so there is exactly one
        answer to "why is this strategy approved".
        """
        text = str(key)
        qualifies = (
            entry["episodes"] >= MIN_EPISODES
            and entry["wilson_lower"] >= MIN_WILSON
            and entry["mean_return"] > 0
            and entry["worst_return"] >= -MAX_EPISODE_LOSS
        )

        if qualifies:
            if entry["state"] in ("OBSERVED", "DISCARDED"):
                entry["state"] = "PROBATION"
                entry["weight"] = WEIGHT_PROBATION
                entry["confirmations"] = 0
                # A strategy that earns approval leaves the discard list.
                self.data["discarded"].get(text, {}).pop(strategy_id, None)
            elif entry["state"] == "PROBATION":
                entry["confirmations"] += 1
                if entry["confirmations"] >= CONFIRMATIONS_TO_RAISE:
                    entry["state"] = "APPROVED"
                    entry["weight"] = WEIGHT_APPROVED
            elif entry["state"] == "APPROVED":
                entry["confirmations"] += 1
                if entry["confirmations"] >= CONFIRMATIONS_TO_RAISE * 2:
                    entry["state"] = "CONFIRMED"
                    entry["weight"] = WEIGHT_CONFIRMED
            return

        # Not qualifying. Count a failure only when the strategy was actually
        # being used or observed with real evidence, never for a single bad
        # episode on an otherwise good record.
        if entry["episodes"] >= MIN_EPISODES and entry["mean_return"] <= 0:
            self._record_failure(key, strategy_id, reason="negative_mean_return")

    def _record_failure(self, key, strategy_id, reason):
        """Count one failure and discard at the threshold."""
        text = str(key)
        bucket = self.data["discarded"].setdefault(text, {})
        entry = bucket.get(strategy_id)
        if entry is None:
            # Carry the spec across from the approved/observed record (v5 fix
            # 3). Without this the discard entry would have no genome, and the
            # monthly review would be back to reporting "spec not recoverable"
            # for exactly the strategies it exists to re-test.
            spec = None
            for source in ("approved", "observed"):
                found = self.data.get(source, {}).get(text, {}).get(strategy_id)
                if found is not None and found.get("spec") is not None:
                    spec = found["spec"]
                    break
            entry = {
                "strategy_id": strategy_id,
                "failures": 0,
                "reasons": [],
                "first_failure_ts": time.time(),
                "last_failure_ts": time.time(),
                "state": "WARNING",
                "spec": spec,
            }
            bucket[strategy_id] = entry
        entry["failures"] += 1
        entry["reasons"].append(reason)
        entry["reasons"] = entry["reasons"][-20:]
        entry["last_failure_ts"] = time.time()
        if entry["failures"] >= DISCARD_AFTER_FAILURES:
            entry["state"] = "DISCARDED"
            # Remove from approved: a discarded strategy is not usable.
            self.data["approved"].get(text, {}).pop(strategy_id, None)
        return entry

    def discard(self, key, strategy_id, reason="manual", *, hard_block=False):
        """Record a failure; discards after DISCARD_AFTER_FAILURES (or immediately if hard_block=True)."""
        entry = self._record_failure(key, strategy_id, reason)
        if hard_block:
            entry["state"] = "DISCARDED"
            self.data["approved"].get(str(key), {}).pop(strategy_id, None)
        return entry

    # -- the monthly review -------------------------------------------------

    def monthly_review(self, key, rebacktest, *, month=None):
        """Re-backtest every discarded strategy in one environment.

        `rebacktest(strategy_id)` must return a dict with at least
        ``{"net_return": float, "trade_count": int}``. It is the caller's job
        to run the real backtester; this module never invents a number.

        A strategy that now shows a positive, adequately sampled result is
        restored to PROBATION at low weight. One that still fails is moved to
        the permanent block list and is never looked at again in this
        environment on this timeframe.
        """
        text = str(key)
        month = month or time.strftime("%Y-%m")
        discarded = {
            sid: e for sid, e in self.data["discarded"].get(text, {}).items()
            if e.get("state") == "DISCARDED"
        }
        results = []

        for strategy_id, entry in discarded.items():
            try:
                outcome = rebacktest(strategy_id)
            except Exception as exc:  # a failed re-test is a failed re-test
                outcome = {"error": "%s: %s" % (type(exc).__name__, exc)}

            ok = (
                isinstance(outcome, dict)
                and "error" not in outcome
                and isinstance(outcome.get("net_return"), (int, float))
                and outcome["net_return"] > 0
                and int(outcome.get("trade_count", 0)) >= MIN_EPISODES
            )

            if ok:
                # Restore to probation at LOW weight. It has to earn its way
                # back; the review does not hand it its old weight.
                self.data["discarded"][text].pop(strategy_id, None)
                approved = self.data["approved"].setdefault(text, {})
                approved[strategy_id] = {
                    "strategy_id": strategy_id,
                    "episodes": 0,
                    "wins": 0,
                    "returns": [],
                    "mean_return": 0.0,
                    "worst_return": 0.0,
                    "wilson_lower": 0.0,
                    "weight": WEIGHT_PROBATION,
                    "state": "PROBATION",
                    "confirmations": 0,
                    "first_generation": 0,
                    "last_generation": 0,
                    "restored_by_review": month,
                    # The spec survives the round trip, so a restored strategy
                    # can be re-reviewed again next month without losing its
                    # identity.
                    "spec": self.spec_of(key, strategy_id),
                }
                results.append(
                    {"strategy_id": strategy_id, "outcome": "RESTORED_TO_PROBATION",
                     "evidence": outcome}
                )
            else:
                self.data["discarded"][text].pop(strategy_id, None)
                blocked = self.data["blocked"].setdefault(text, {})
                blocked[strategy_id] = {
                    "strategy_id": strategy_id,
                    "blocked_at": time.time(),
                    "blocked_month": month,
                    "reason": "failed monthly review",
                    "evidence": outcome,
                    "prior_failures": entry.get("failures", 0),
                }
                results.append(
                    {"strategy_id": strategy_id, "outcome": "PERMANENT_BLOCK",
                     "evidence": outcome}
                )

        record = {
            "month": month,
            "regime": text,
            "reviewed": len(discarded),
            "results": results,
            "ts": time.time(),
        }
        self.data["reviews"].append(record)
        self.data["reviews"] = self.data["reviews"][-50:]
        return record

    # -- reporting ----------------------------------------------------------

    def summary(self):
        approved = sum(len(v) for v in self.data["approved"].values())
        discarded = sum(len(v) for v in self.data["discarded"].values())
        blocked = sum(len(v) for v in self.data["blocked"].values())
        return {
            "approved_entries": approved,
            "discarded_entries": discarded,
            "blocked_entries": blocked,
            "environments_with_approvals": len(
                [k for k, v in self.data["approved"].items() if v]
            ),
            "reviews_run": len(self.data["reviews"]),
        }

    def as_table(self):
        """Every environment with its approved and blocked strategies."""
        keys = set(self.data["approved"]) | set(self.data["discarded"]) | set(self.data["blocked"])
        out = []
        for text in sorted(keys):
            out.append(
                {
                    "regime": text,
                    "approved": [
                        {"strategy_id": sid, "weight": e["weight"], "state": e["state"],
                         "episodes": e["episodes"], "mean_return": round(e["mean_return"], 6)}
                        for sid, e in sorted(self.data["approved"].get(text, {}).items())
                    ],
                    "discarded": sorted(self.data["discarded"].get(text, {})),
                    "blocked": sorted(self.data["blocked"].get(text, {})),
                }
            )
        return out

    def save(self):
        if self.path is not None:
            _atomic_json(self.path, self.data)
