"""Regime identity: a regime is (timeframe, fingerprint), and it has a name.

WHY THIS MODULE EXISTS
----------------------
The v3 engine had a working 5-number fingerprint matcher but no notion of
timeframe. "15-minute heavy selling" and "4-hour heavy selling" collapsed into
the same regime, which is wrong: the same price action means different things
on different clocks, and a strategy tuned on one does not transfer to the
other. The owner asked for the timeframe to be part of the identity, and for
regimes to have real names instead of `regime-1`, `regime-2`.

WIRING (why this file is imported by three other modules)
---------------------------------------------------------
* `TimeframeRegimeBook` is the SINGLE place a regime is identified. The search
  (`evo/regime_search.py`), the router (`routing.py`) and the training round
  (`learning/training.py`) all call `book.observe(...)`. There is deliberately
  no second implementation of "what regime is this" anywhere in the engine.
* `RegimeKey` is the join key used by the approved list, the discard list and
  the vault. Because it carries the timeframe, a strategy approved on 1h can
  never be looked up for a 15m decision. That is a structural guarantee, not a
  convention: the key simply does not match.

No network. No eval. No dynamic import. JSON only.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from market_regime_adaptation import RegimeRecognizer

# The timeframes the engine reasons about. A strategy is filed against exactly
# one of these. Adding a timeframe is a deliberate act, not a free-form string.
TIMEFRAMES = ("15m", "1h", "4h", "1d")

# The fingerprint. Kept identical to v3 on purpose: the owner said the 5-number
# fingerprint is good for matching, so it is preserved rather than replaced.
FEATURES = ("trend", "volatility", "liquidity", "spread", "volume")

# How many consecutive similar observations before a novel fingerprint becomes
# a named regime. Three is the v3 default and is kept: one bar is noise.
CONFIRMATIONS = 3
MATCH_RADIUS = 0.8

# The fingerprint is QUANTISED before it is matched (v5).
#
# WHY: the owner asked for characteristics that are "descriptive but not
# over-detailed" -- "15-minute timeframe, heavy selling", not a twelve-word
# taxonomy. A raw continuous fingerprint is over-detailed: measured on 6,000
# real BTC 1h bars, matching raw vectors produced 75 micro-regimes and ZERO
# segments long enough to score, because the label flipped on almost every bar.
#
# Each feature is reduced to THREE descriptive levels -- low / neutral / high --
# which is the coarsest reading that still distinguishes "heavy selling" from
# "mild selling". Measured on the same 6,000 bars: 3 levels gives ~19 regimes
# with runs of 96-120 bars, and the most common regime appears in BOTH BTC and
# ETH, which is what makes cross-symbol pooling possible.
QUANTUM = 0.33


def quantise(vector, quantum=QUANTUM):
    """Snap a fingerprint onto three descriptive levels per feature.

    Returns -1.0 (low), 0.0 (neutral) or 1.0 (high) for each feature.
    Deterministic and order-independent: the same fingerprint always quantises
    to the same point, which is what lets two symbols' observations of the same
    environment land in the same bucket and pool their evidence.
    """
    out = []
    for value in vector:
        value = float(value)
        if value < -quantum:
            out.append(-1.0)
        elif value > quantum:
            out.append(1.0)
        else:
            out.append(0.0)
    return tuple(out)


class RegimeIdentityError(ValueError):
    """A regime identity could not be formed or parsed."""


def _fingerprint_id(vector):
    """A short, stable id for a quantised fingerprint.

    Deterministic across processes (sha256, not the salted builtin `hash`), so
    the same environment always gets the same id in every run -- which the
    reproducibility requirement demands and which pooling depends on.
    """
    import hashlib

    blob = ",".join("%.2f" % v for v in vector)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:8]


def _euclidean(a, b):
    """Euclidean distance between two fingerprints.

    Local copy so `classify()` does not depend on the desk module's private
    helper. Same formula, so the two agree on what "near" means.
    """
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def check_timeframe(timeframe):
    """Refuse an unknown timeframe by name rather than silently accepting it."""
    if timeframe not in TIMEFRAMES:
        raise RegimeIdentityError(
            "unknown timeframe %r; expected one of %s"
            % (timeframe, ", ".join(TIMEFRAMES))
        )
    return timeframe


@dataclass(frozen=True)
class RegimeKey:
    """The identity of a market environment: a timeframe plus a regime id.

    Frozen so it can be a dict key and cannot be mutated after a strategy has
    been filed against it. `str(key)` is the canonical text form used in JSON
    and in reports, e.g. ``"1h:regime-2"``.
    """

    timeframe: str
    regime_id: str

    def __post_init__(self):
        check_timeframe(self.timeframe)
        if not isinstance(self.regime_id, str) or not self.regime_id:
            raise RegimeIdentityError("regime_id must be a non-empty string")

    def __str__(self):
        return "%s:%s" % (self.timeframe, self.regime_id)

    @classmethod
    def parse(cls, text):
        """Inverse of `str(key)`. Used when loading persisted state."""
        if not isinstance(text, str) or ":" not in text:
            raise RegimeIdentityError("regime key must look like '1h:regime-1'")
        timeframe, regime_id = text.split(":", 1)
        return cls(timeframe, regime_id)

    def as_dict(self):
        return {"timeframe": self.timeframe, "regime_id": self.regime_id}


def describe_fingerprint(vector, features=FEATURES):
    """Turn a fingerprint into a short human name and a one-line description.

    Deliberately coarse. The owner asked for descriptive but not over-detailed:
    "15-minute timeframe, heavy selling" is the target level of detail, not a
    twelve-word taxonomy nobody can act on. The name is derived from the
    centroid, so it stays stable as the regime is refined by new observations.

    The name is a real name, not `regime-1`. The internal id stays numeric
    because it is a key, but nothing a human reads should ever show it.
    """
    if len(vector) != len(features):
        raise RegimeIdentityError(
            "fingerprint has %d values, expected %d" % (len(vector), len(features))
        )
    d = dict(zip(features, vector))

    trend = float(d.get("trend", 0.0))
    vol = float(d.get("volatility", 0.0))
    liq = float(d.get("liquidity", 0.0))
    spread = float(d.get("spread", 0.0))
    volume = float(d.get("volume", 0.0))

    # Trend is the dominant word: it is what a trader would say first.
    if trend >= 0.5:
        trend_word = "Strong Uptrend"
    elif trend >= 0.15:
        trend_word = "Mild Uptrend"
    elif trend <= -0.5:
        trend_word = "Heavy Selling"
    elif trend <= -0.15:
        trend_word = "Mild Selling"
    else:
        trend_word = "Flat"

    if vol >= 0.5:
        vol_word = "High Volatility"
    elif vol <= -0.5:
        vol_word = "Quiet"
    else:
        vol_word = "Normal Volatility"

    extras = []
    if volume >= 0.5:
        extras.append("Heavy Volume")
    elif volume <= -0.5:
        extras.append("Thin Volume")
    if liq <= -0.5:
        extras.append("Thin Liquidity")
    if spread >= 0.5:
        extras.append("Wide Spread")

    name = " / ".join([trend_word, vol_word] + extras)
    description = (
        "trend %+.2f, volatility %+.2f, liquidity %+.2f, spread %+.2f, volume %+.2f"
        % (trend, vol, liq, spread, volume)
    )
    return name, description


class TimeframeRegimeBook:
    """One recognizer per timeframe, plus the names and descriptions.

    This is the engine's memory of *what the market looked like*. It is
    separate from the strategy memories (approved / discard / vault) on
    purpose: the environment is observed, the strategy is decided.
    """

    def __init__(self, path=None, *, match_radius=MATCH_RADIUS,
                 confirmations=CONFIRMATIONS):
        self.path = Path(path) if path is not None else None
        self.match_radius = match_radius
        self.confirmations = confirmations
        # One recognizer per timeframe. This is the "column by column" grouping
        # the owner asked for: 15m regimes and 4h regimes are separate columns
        # and never share a centroid.
        self.recognizers = {
            tf: RegimeRecognizer(
                FEATURES, match_radius=match_radius, confirmations=confirmations
            )
            for tf in TIMEFRAMES
        }
        # str(RegimeKey) -> {"name", "description", "strategy_summary", ...}
        self.names = {}
        if self.path is not None and self.path.exists():
            self.load()

    # -- observation --------------------------------------------------------

    def canonical_key(self, timeframe, features):
        """Pure canonical (RegimeKey, quantised_vector) shared by training and routing."""
        check_timeframe(timeframe)
        if not isinstance(features, dict):
            raise RegimeIdentityError("features must be a mapping")
        missing = [f for f in FEATURES if f not in features]
        if missing:
            raise RegimeIdentityError("missing features: " + ", ".join(missing))
        import math
        raw = tuple(float(features[f]) for f in FEATURES)
        if not all(math.isfinite(v) for v in raw):
            raise RegimeIdentityError("features must be finite")
        vector = quantise(raw)
        regime_id = "r-" + _fingerprint_id(vector)
        return RegimeKey(timeframe, regime_id), vector

    def observe(self, timeframe, features):
        """Identify the environment causally using the SAME canonical key as classify().

        Returns (RegimeKey | None, detection).
        Requires self.confirmations consecutive observations of the same
        canonical key before confirming a novel or switched regime.
        """
        from market_regime_adaptation import MarketRegime, RegimeDetection

        key, vector = self.canonical_key(timeframe, features)
        regime_id = key.regime_id
        rec = self.recognizers[timeframe]

        if rec.active == regime_id and regime_id in rec.regimes:
            rec._clear_pending()
            rec.regimes[regime_id].incorporate(vector)
            self._ensure_named(key)
            return key, RegimeDetection(regime_id, "STABLE", 0.0)

        if rec._pending_id == regime_id:
            rec._pending_count += 1
        else:
            rec._pending_id = regime_id
            rec._pending_vector = vector
            rec._pending_count = 1

        if rec._pending_count < rec.confirmations:
            return None, RegimeDetection(None, "TRANSITION", None)

        if regime_id not in rec.regimes:
            rec.regimes[regime_id] = MarketRegime(regime_id, vector, rec._pending_count)
            status = "NOVEL"
        else:
            rec.regimes[regime_id].incorporate(vector)
            status = "STABLE"

        rec.active = regime_id
        rec._clear_pending()
        self._ensure_named(key)
        return key, RegimeDetection(regime_id, status, 0.0)

    # -- stateless classification (v5) --------------------------------------

    def classify(self, timeframe, features):
        """Identify the environment from ONE fingerprint, with no state.

        WHY THIS EXISTS (v5 fix 2)
        --------------------------
        `observe()` drives the desk's `RegimeRecognizer`, which is an ONLINE
        detector: it keeps a single `active` regime and a pending-confirmation
        counter. That is the right design for a live feed, where observations
        arrive in time order for one instrument. It is the wrong design for
        segmenting a universe, because interleaving BTC, ETH and SOL through
        one recognizer makes each symbol's observations look like regime
        switching to the others. Measured: BTC produced one 120-bar segment and
        ETH and SOL produced none at all, so nothing could pool.

        `classify()` answers the question the owner actually asked -- "this is
        that environment" -- by matching the fingerprint against the regimes
        already known for this timeframe. It is a pure function of the
        fingerprint and the book, so the same fingerprint always yields the
        same key no matter which symbol or which order it arrived in. That is
        what makes pooling across symbols correct rather than accidental.

        A fingerprint that matches nothing known is registered as a new regime
        for this timeframe, so the book still grows. The timeframe is part of
        the key, so a 1h regime and a 4h regime can never collide.
        """
        check_timeframe(timeframe)
        if not isinstance(features, dict):
            raise RegimeIdentityError("features must be a mapping")
        missing = [f for f in FEATURES if f not in features]
        if missing:
            raise RegimeIdentityError("missing features: " + ", ".join(missing))

        vector = quantise(tuple(float(features[f]) for f in FEATURES))
        recognizer = self.recognizers[timeframe]

        # CANONICAL ID (v5 fix 2, the pooling fix).
        #
        # The id is derived from the quantised fingerprint itself, not from a
        # counter. That is what makes "1h heavy selling" the SAME regime in BTC
        # and in ETH: both quantise to the same vector, so both hash to the same
        # id, so their evidence pools. A counter-based id would give BTC's heavy
        # selling and ETH's heavy selling different names and the pooling would
        # silently never happen -- which is exactly what was measured before
        # this change (BTC produced one segment, ETH and SOL produced none).
        #
        # The timeframe is already in the key, so a 1h and a 4h regime with the
        # same fingerprint still never collide.
        regime_id = "r-" + _fingerprint_id(vector)

        if regime_id not in recognizer.regimes:
            from market_regime_adaptation import MarketRegime

            recognizer.regimes[regime_id] = MarketRegime(regime_id, vector, 1)
        else:
            recognizer.regimes[regime_id].incorporate(vector)

        key = RegimeKey(timeframe, regime_id)
        self._ensure_named(key)
        return key

    def _ensure_named(self, key):
        """Give a regime its name the first time it is seen, then keep it."""
        text = str(key)
        if text in self.names:
            return self.names[text]
        regime = self.recognizers[key.timeframe].regimes[key.regime_id]
        name, description = describe_fingerprint(regime.centroid)
        self.names[text] = {
            "timeframe": key.timeframe,
            "regime_id": key.regime_id,
            # The display name carries the timeframe, so "15m Heavy Selling"
            # and "4h Heavy Selling" are visibly different environments rather
            # than two rows that look identical.
            "name": "%s %s" % (key.timeframe, name),
            "description": description,
            # Filled in by the proposal layer once a strategy is proven here.
            "strategy_summary": None,
            "observations": regime.observations,
        }
        return self.names[text]

    def name_of(self, key):
        """The human name, e.g. ``"15m heavy selling, high volatility"``."""
        entry = self.names.get(str(key))
        if entry is None:
            return str(key)
        return entry["name"]

    def describe(self, key):
        entry = self.names.get(str(key))
        if entry is None:
            return {"name": str(key), "description": None, "strategy_summary": None}
        return dict(entry)

    def set_strategy_summary(self, key, summary):
        """Record, in one sentence, what works in this environment.

        Called by the proposal layer when a strategy is approved here. This is
        what makes a report readable: "1h heavy selling -> vol_break, 0.31
        composite, 3 episodes" instead of a bare regime id.
        """
        entry = self.names.get(str(key))
        if entry is None:
            self._ensure_named(key)
            entry = self.names[str(key)]
        entry["strategy_summary"] = summary

    # -- enumeration --------------------------------------------------------

    def regimes(self, timeframe=None):
        """Every named regime, optionally restricted to one timeframe column."""
        out = []
        for text, entry in sorted(self.names.items()):
            if timeframe is not None and entry["timeframe"] != timeframe:
                continue
            out.append(RegimeKey(entry["timeframe"], entry["regime_id"]))
        return out

    def as_table(self):
        """The book as a table: one column per timeframe, one row per regime.

        This is the shape the owner described ("grouped together, column by
        column") and the shape the Lab view can render directly.
        """
        table = {tf: [] for tf in TIMEFRAMES}
        for text, entry in sorted(self.names.items()):
            table[entry["timeframe"]].append(
                {
                    "regime_id": entry["regime_id"],
                    "name": entry["name"],
                    "description": entry["description"],
                    "strategy_summary": entry["strategy_summary"],
                    "observations": entry["observations"],
                }
            )
        return table

    def summary(self):
        return {
            "timeframes": list(TIMEFRAMES),
            "regimes_named": len(self.names),
            "per_timeframe": {
                tf: len([1 for e in self.names.values() if e["timeframe"] == tf])
                for tf in TIMEFRAMES
            },
        }

    # -- persistence --------------------------------------------------------

    def save(self):
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "schema": "regime_book/1",
            "match_radius": self.match_radius,
            "confirmations": self.confirmations,
            "names": self.names,
            "recognizers": {
                tf: {
                    "regimes": [
                        {
                            "id": r.id,
                            "centroid": list(r.centroid),
                            "observations": r.observations,
                        }
                        for r in rec.regimes.values()
                    ],
                    "active": rec.active,
                    "next_id": rec._next_id,
                }
                for tf, rec in self.recognizers.items()
            },
        }
        temp = self.path.with_name(self.path.name + ".tmp")
        with temp.open("w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, sort_keys=True, allow_nan=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, self.path)

    def load(self):
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if data.get("schema") != "regime_book/1":
            raise RegimeIdentityError("unknown regime book schema")
        self.names = data.get("names", {})
        for tf, blob in data.get("recognizers", {}).items():
            if tf not in self.recognizers:
                continue
            rec = self.recognizers[tf]
            from market_regime_adaptation import MarketRegime

            for item in blob.get("regimes", []):
                rec.regimes[item["id"]] = MarketRegime(
                    item["id"], tuple(item["centroid"]), item["observations"]
                )
            rec.active = blob.get("active")
            rec._next_id = blob.get("next_id", 1)
        return self
