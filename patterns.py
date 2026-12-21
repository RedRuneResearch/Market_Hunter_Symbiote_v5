"""Named candlestick patterns, as ADDITIONAL environment characteristics.

WHY THIS MODULE EXISTS
----------------------
The engine's signal families are trait-based (trend in sigma units, tight
range, breakout margin). The owner asked for named patterns to be added
*alongside* the traits, not to replace them: a hammer or three black crows is a
shape a human recognises, and it is a useful extra descriptor of the
environment and of the price action worth acting on.

DESIGN RULE THAT MATTERS
------------------------
A pattern detector is a *descriptor*, never a signal. It returns a name and a
strength; it does not decide to trade. That keeps the veto set and the frozen
wall untouched: adding a pattern cannot widen a risk limit or bypass a gate.
The pattern is fed into the regime fingerprint as an extra characteristic and
into the vault's precursor analysis as a candidate precursor.

Every detector is a pure function of the bars it is given, uses only bars up to
and including the last one, and never looks forward. That is what makes it safe
to use in a walk-forward evaluation.

No network. No eval. No dynamic import.
"""
from __future__ import annotations

import math

# The named patterns this module can identify. Kept as a tuple so a report can
# enumerate them and a test can assert the set has not silently shrunk.
PATTERNS = (
    "hammer",
    "shooting_star",
    "doji",
    "bullish_engulfing",
    "bearish_engulfing",
    "three_white_soldiers",
    "three_black_crows",
    "bullish_flag",
    "bearish_flag",
    "inside_bar",
    "outside_bar",
    "marubozu",
)


class PatternError(ValueError):
    """A bar series could not be read for pattern detection."""


def _body(bar):
    return abs(bar["c"] - bar["o"])


def _range(bar):
    return bar["h"] - bar["l"]


def _upper_wick(bar):
    return bar["h"] - max(bar["o"], bar["c"])


def _lower_wick(bar):
    return min(bar["o"], bar["c"]) - bar["l"]


def _is_bull(bar):
    return bar["c"] > bar["o"]


def _is_bear(bar):
    return bar["c"] < bar["o"]


def _valid(bar):
    return (
        isinstance(bar, dict)
        and all(k in bar for k in ("o", "h", "l", "c"))
        and all(
            isinstance(bar[k], (int, float)) and not isinstance(bar[k], bool)
            and math.isfinite(bar[k])
            for k in ("o", "h", "l", "c")
        )
        and bar["h"] >= bar["l"] > 0
    )


def _single(bar):
    """Patterns that need one bar. Returns (name, strength) or None."""
    rng = _range(bar)
    if rng <= 0:
        return None
    body = _body(bar)
    upper = _upper_wick(bar)
    lower = _lower_wick(bar)

    # Doji: body is a tiny fraction of the range. Indecision.
    if body <= 0.10 * rng:
        return "doji", 1.0 - (body / rng)

    # Marubozu: almost no wicks, a full-body bar. Conviction.
    if body >= 0.90 * rng:
        return "marubozu", body / rng

    # Hammer: long lower wick, small body near the top. Rejection of lows.
    if lower >= 2.0 * body and upper <= 0.3 * body and body > 0:
        return "hammer", min(1.0, lower / rng)

    # Shooting star: long upper wick, small body near the bottom.
    if upper >= 2.0 * body and lower <= 0.3 * body and body > 0:
        return "shooting_star", min(1.0, upper / rng)

    return None


def _pair(prev, bar):
    """Patterns that need two bars."""
    # Engulfing: the second body fully covers the first, in the opposite
    # direction. A reversal shape.
    if _is_bear(prev) and _is_bull(bar):
        if bar["c"] >= prev["o"] and bar["o"] <= prev["c"]:
            return "bullish_engulfing", min(1.0, _body(bar) / max(_body(prev), 1e-12) / 2.0)
    if _is_bull(prev) and _is_bear(bar):
        if bar["c"] <= prev["o"] and bar["o"] >= prev["c"]:
            return "bearish_engulfing", min(1.0, _body(bar) / max(_body(prev), 1e-12) / 2.0)

    # Inside bar: the whole range is inside the previous bar. Compression.
    if bar["h"] <= prev["h"] and bar["l"] >= prev["l"]:
        return "inside_bar", 1.0 - (_range(bar) / max(_range(prev), 1e-12))

    # Outside bar: the range engulfs the previous bar. Expansion.
    if bar["h"] >= prev["h"] and bar["l"] <= prev["l"]:
        return "outside_bar", min(1.0, _range(bar) / max(_range(prev), 1e-12) - 1.0)

    return None


def _triple(a, b, c):
    """Patterns that need three bars."""
    # Three white soldiers: three consecutive bullish closes, each higher.
    if _is_bull(a) and _is_bull(b) and _is_bull(c):
        if b["c"] > a["c"] and c["c"] > b["c"]:
            return "three_white_soldiers", 1.0
    # Three black crows: three consecutive bearish closes, each lower.
    if _is_bear(a) and _is_bear(b) and _is_bear(c):
        if b["c"] < a["c"] and c["c"] < b["c"]:
            return "three_black_crows", 1.0
    return None


def _flag(bars, lookback=12, pole_bars=6):
    """Flag: a sharp pole followed by a tight, drifting consolidation.

    This is the named version of the shape the `vol_break` family trades. It is
    reported as a descriptor so the vault can ask "did a flag precede this
    move?" without the signal family having to be re-derived.
    """
    if len(bars) < lookback + pole_bars:
        return None
    pole = bars[-(lookback + pole_bars):-lookback]
    cons = bars[-lookback:]
    if not pole or not cons:
        return None
    pole_move = math.log(pole[-1]["c"] / pole[0]["c"]) if pole[0]["c"] > 0 else 0.0
    highs = [b["h"] for b in cons]
    lows = [b["l"] for b in cons]
    if not highs or not lows or min(lows) <= 0:
        return None
    cons_width = math.log(max(highs) / min(lows))
    # A flag needs a real pole and a genuinely tight consolidation.
    if abs(pole_move) < 0.02 or cons_width > abs(pole_move) * 0.5:
        return None
    if pole_move > 0:
        return "bullish_flag", min(1.0, abs(pole_move) / max(cons_width, 1e-12) / 10.0)
    return "bearish_flag", min(1.0, abs(pole_move) / max(cons_width, 1e-12) / 10.0)


def detect(bars, index=None):
    """Identify every named pattern present at ``index`` (default: last bar).

    Returns a list of ``{"pattern", "strength", "bars"}`` dicts, strongest
    first. An empty list is a valid answer: most bars are not a named pattern,
    and pretending otherwise would make the descriptor useless.

    Only bars at or before ``index`` are read. There is no forward look.
    """
    if not isinstance(bars, list) or not bars:
        raise PatternError("bars must be a non-empty list")
    i = len(bars) - 1 if index is None else int(index)
    if not 0 <= i < len(bars):
        raise PatternError("index %r outside the bar series" % (index,))
    window = bars[: i + 1]
    if not all(_valid(b) for b in window[-4:]):
        raise PatternError("malformed OHLC in the detection window")

    found = []
    bar = window[-1]

    single = _single(bar)
    if single:
        found.append({"pattern": single[0], "strength": round(single[1], 4), "bars": 1})

    if len(window) >= 2:
        pair = _pair(window[-2], bar)
        if pair:
            found.append({"pattern": pair[0], "strength": round(pair[1], 4), "bars": 2})

    if len(window) >= 3:
        triple = _triple(window[-3], window[-2], bar)
        if triple:
            found.append({"pattern": triple[0], "strength": round(triple[1], 4), "bars": 3})

    flag = _flag(window)
    if flag:
        found.append({"pattern": flag[0], "strength": round(flag[1], 4), "bars": 18})

    return sorted(found, key=lambda x: -x["strength"])


def pattern_vector(bars, index=None):
    """A fixed-length 0/1 vector over PATTERNS, for use as a fingerprint input.

    A fixed shape matters: the regime recognizer needs a stable number of
    dimensions, so a pattern that is absent is a 0, not a missing key.
    """
    present = {p["pattern"] for p in detect(bars, index)}
    return {name: (1.0 if name in present else 0.0) for name in PATTERNS}


def dominant(bars, index=None):
    """The single strongest pattern name, or None. Convenience for reports."""
    found = detect(bars, index)
    return found[0]["pattern"] if found else None


def scan(bars, start=0, end=None):
    """Count every pattern occurrence across a series. Used by the vault.

    Returns ``{pattern: {"count": n, "mean_strength": x}}``. This is how the
    precursor analyser asks "what shapes actually preceded the moves I care
    about" over a whole history rather than one bar at a time.
    """
    if not isinstance(bars, list) or not bars:
        raise PatternError("bars must be a non-empty list")
    end = len(bars) if end is None else min(int(end), len(bars))
    counts = {}
    for i in range(max(0, int(start)), end):
        try:
            found = detect(bars, i)
        except PatternError:
            continue
        for item in found:
            bucket = counts.setdefault(item["pattern"], {"count": 0, "strength_sum": 0.0})
            bucket["count"] += 1
            bucket["strength_sum"] += item["strength"]
    return {
        name: {
            "count": b["count"],
            "mean_strength": round(b["strength_sum"] / b["count"], 4) if b["count"] else 0.0,
        }
        for name, b in sorted(counts.items(), key=lambda kv: -kv[1]["count"])
    }
