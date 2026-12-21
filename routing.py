"""The router: identify the environment, then look up what works there.

WHY THIS MODULE EXISTS
----------------------
In v3 the regime layer and the search sat beside each other and never met. The
owner's description is a sequence, and this module is that sequence in code:

    1. identify the environment   (timeframe + fingerprint)  -> RegimeKey
    2. look up what is proven there                          -> approved list
    3. if nothing is proven, say so and go and find out      -> RESEARCH
    4. never use something that is discarded or blocked      -> discard list

Every decision the engine makes about "what should I be doing right now" goes
through `route()`. The search calls `route()` too, so the optimiser and the
decision path cannot disagree about which strategies are eligible.

WIRING (who calls this)
-----------------------
* `evo/regime_search.py` calls `route()` once per environment before scoring,
  and uses `eligible_ids` to skip blocked strategies.
* `learning/training.py` calls `route()` to decide what to propose.
* `engine_entrypoint.py` exposes it as the `route` command.

WHAT IT DELIBERATELY DOES NOT DO
--------------------------------
It does not trade, size a position, or approve anything. It returns a decision
object: PAPER_USE with a strategy and a weight, or RESEARCH with a reason. The
promotion decision stays with a human.

No network. No eval. No dynamic import.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from regime_exclusions import RegimeExclusionLedger
from regime_identity import RegimeKey, TimeframeRegimeBook
from strategy_registry import StrategyRegistry


@dataclass(frozen=True)
class RouteDecision:
    """The answer to "what should be used in this environment, and why".

    `action` is one of:
        PAPER_USE  a proven strategy exists here; use it at `weight`
        RESEARCH   the environment is known but nothing is proven here
        HOLD       the environment is not yet identified (transition/novel)
        BLOCKED    the only candidates here are discarded or blocked
    """

    action: str
    timeframe: str
    regime: str | None
    regime_name: str | None
    strategy_id: str | None
    weight: float
    reason: str
    candidates: tuple = field(default_factory=tuple)

    def as_dict(self):
        return {
            "action": self.action,
            "timeframe": self.timeframe,
            "regime": self.regime,
            "regime_name": self.regime_name,
            "strategy_id": self.strategy_id,
            "weight": self.weight,
            "reason": self.reason,
            "candidates": list(self.candidates),
        }


class EnvironmentRouter:
    """The single decision path from market environment to strategy."""

    def __init__(self, book, registry, *, exclusions=None):
        if not isinstance(book, TimeframeRegimeBook):
            raise TypeError("book must be a TimeframeRegimeBook")
        if not isinstance(registry, StrategyRegistry):
            raise TypeError("registry must be a StrategyRegistry")
        self.book = book
        self.registry = registry
        self.exclusions = exclusions if exclusions is not None else RegimeExclusionLedger()
        self.history = []

    # -- the one entry point ------------------------------------------------

    def route(self, timeframe, features, *, record=True):
        """Identify the environment and return what to do in it.

        This is the function the rest of the engine calls. It is intentionally
        the ONLY way to get from a fingerprint to a strategy, so there is one
        answer to "why did the engine pick this".
        """
        key, detection = self.book.observe(timeframe, features)

        if key is None:
            decision = RouteDecision(
                action="HOLD",
                timeframe=timeframe,
                regime=None,
                regime_name=None,
                strategy_id=None,
                weight=0.0,
                reason="environment not yet identified (%s); confirmation pending"
                % detection.status,
            )
            if record:
                self.history.append(decision)
            return decision

        name = self.book.name_of(key)
        approved = self.registry.approved_for(key)

        # Filter out anything blocked. The registry already refuses to record
        # outcomes for blocked strategies, but the router must also refuse to
        # *select* one, in case a stale entry survived a manual edit.
        def _is_excluded_entry(entry):
            sid = entry["strategy_id"]
            if self.exclusions.is_excluded(str(key), sid):
                return True
            spec = entry.get("spec")
            if isinstance(spec, dict) and spec.get("signal"):
                if self.exclusions.is_excluded(str(key), spec["signal"]):
                    return True
            return False

        usable = [
            e for e in approved
            if not self.registry.is_blocked(key, e["strategy_id"])
            and not _is_excluded_entry(e)
        ]

        if usable:
            best = usable[0]
            decision = RouteDecision(
                action="PAPER_USE",
                timeframe=timeframe,
                regime=key.regime_id,
                regime_name=name,
                strategy_id=best["strategy_id"],
                weight=float(best["weight"]),
                reason="proven in this environment: %d episodes, mean %.4f, "
                       "wilson lower %.3f, state %s"
                       % (best["episodes"], best["mean_return"],
                          best["wilson_lower"], best["state"]),
                candidates=tuple(e["strategy_id"] for e in usable),
            )
        else:
            blocked_here = sorted(self.registry.data["blocked"].get(str(key), {}))
            discarded_here = sorted(
                sid for sid, e in self.registry.data["discarded"].get(str(key), {}).items()
                if e.get("state") == "DISCARDED"
            )
            excluded_here = self.exclusions.excluded_families(str(key))
            if blocked_here or discarded_here or excluded_here:
                decision = RouteDecision(
                    action="BLOCKED",
                    timeframe=timeframe,
                    regime=key.regime_id,
                    regime_name=name,
                    strategy_id=None,
                    weight=0.0,
                    reason="every candidate here is discarded, blocked, or excluded "
                           "(blocked: %s; discarded: %s; excluded: %s)"
                           % (", ".join(blocked_here) or "none",
                              ", ".join(discarded_here) or "none",
                              ", ".join(excluded_here) or "none"),
                )
            else:
                decision = RouteDecision(
                    action="RESEARCH",
                    timeframe=timeframe,
                    regime=key.regime_id,
                    regime_name=name,
                    strategy_id=None,
                    weight=0.0,
                    reason="environment known, nothing proven here yet; "
                           "the search should look for a specialist",
                )

        if record:
            self.history.append(decision)
        return decision

    # -- helpers the search uses -------------------------------------------

    def eligible_ids(self, key):
        """Strategy ids the search may evaluate in this environment.

        Returns None when the environment has no history at all, meaning "no
        restriction yet". Returns a (possibly empty) set once anything has been
        discarded or blocked here, so the search cannot re-propose a dead idea.
        """
        text = str(key)
        blocked = set(self.registry.data["blocked"].get(text, {}))
        discarded = set(self.registry.data["discarded"].get(text, {}))
        if not blocked and not discarded:
            return None
        return blocked | discarded

    def is_usable(self, key, strategy_id, *, strategy_family=None):
        """One call the search makes before spending compute on a genome."""
        if self.registry.is_blocked(key, strategy_id):
            return False
        if self.exclusions.is_excluded(str(key), strategy_id):
            return False
        if strategy_family and self.exclusions.is_excluded(str(key), strategy_family):
            return False
        return True

    def excluded_families(self, regime_label):
        """Return strategy families explicitly marked DO_NOT_RUN in this regime."""
        return self.exclusions.excluded_families(str(regime_label))

    def open_strategy_space(self, regime_label, candidate_families=None):
        """Return untested/viable strategy families still open in this regime."""
        return self.exclusions.open_strategy_space(
            str(regime_label), candidate_families=candidate_families
        )

    def summary(self):
        counts = {}
        for d in self.history:
            counts[d.action] = counts.get(d.action, 0) + 1
        return {
            "decisions": len(self.history),
            "by_action": counts,
            "regimes_named": self.book.summary()["regimes_named"],
            "registry": self.registry.summary(),
        }
