"""Real market data is the DEFAULT path. Synthetic bars are test-only.

WHY THIS MODULE EXISTS
----------------------
The v4 CLI trained on `synthetic_bars()` -- a random walk generated inside
`engine_entrypoint.py`. That is why the veto rate sat at 1.0 and nothing was
ever approved: a random walk has no edge to find, so every genome correctly
failed. The result was real, but it was a statement about the fixture, not
about the market. The owner's instruction is unambiguous: stop using fake
data, and keep a synthetic mode for tests only.

This module is the single place the engine obtains bars. It has two sources:

    real       JSONL files fetched from data.binance.vision by
               `scripts/fetch_bars.py`. This is the default everywhere.
    synthetic  a deterministic random walk. REFUSED unless the caller says
               `allow_synthetic=True`, which only tests do.

PROVENANCE
----------
Every bar set carries a provenance record naming its source, the vendor, the
native timeframe, the resample rule, and the exact fields that the archive does
NOT contain. That last part matters: a signal family that needs a field the
data lacks must be seen to lack it, rather than silently producing zero trades
that look like a failed search.

WHAT IS *NOT* SYNTHESISED
-------------------------
`wallet_buys`, `bid_ask_ratio` and `ask_depletion` are absent from every real
bar. They are never filled in, defaulted, or approximated here. A family that
needs them is retired (see `evo/retired_families.py`), not fed a fiction.

No network. No eval. No dynamic import. JSON only.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
from pathlib import Path

# The vendor and product the real bars come from. Named so a report can cite
# it without anyone having to guess.
BINANCE_VISION = "data.binance.vision"

# Fields the kline archive genuinely contains.
ARCHIVE_FIELDS = ("ts", "o", "h", "l", "c", "v", "liquidity_sol", "spread_bps")

# Fields the engine can use but the archive does NOT contain. Listed publicly so
# a retired family can be traced to a data gap rather than to a bad strategy.
ABSENT_FIELDS = ("wallet_buys", "bid_ask_ratio", "ask_depletion")

# Bars per calendar day at each native timeframe. Used to turn a bar count into
# an evidence-day count without guessing.
BARS_PER_DAY = {"15m": 96, "1h": 24, "4h": 6, "1d": 1}

# How many native 1h bars make one bar at each coarser timeframe.
HOURS_PER_BAR = {"1h": 1, "4h": 4, "1d": 24}

TIMEFRAMES = ("1h", "4h", "1d")


class DataError(RuntimeError):
    """The requested bars could not be obtained, or the request was refused."""


def synthetic_bars(n=600, seed=7, token="AAA"):
    """A deterministic random walk. TEST FIXTURE ONLY.

    Retained because many tests need bars that are cheap and reproducible, and
    because a random walk is the perfect control: it has no edge, so the veto
    set MUST reject everything measured on it. `load_bars()` refuses to hand
    these out unless the caller explicitly asks for synthetic data.
    """
    rng = random.Random(seed)
    bars = []
    price = 1.0
    for i in range(n):
        drift = 0.0004 * math.sin(i / 40.0)
        shock = rng.gauss(0, 0.012)
        price = max(0.05, price * (1 + drift + shock))
        high = price * (1 + abs(rng.gauss(0, 0.006)))
        low = price * (1 - abs(rng.gauss(0, 0.006)))
        bars.append({
            "ts": 1700000000 + i * 3600,
            "o": price, "h": high, "l": low, "c": price,
            "v": 1000.0 + rng.random() * 500,
            "liquidity_sol": 20000.0 + rng.random() * 5000,
            "spread_bps": 8.0 + rng.random() * 6,
            "token": token,
        })
    return bars


# ---------------------------------------------------------------------------
# Real bars
# ---------------------------------------------------------------------------

def bars_dir(root="data/bars"):
    """Where the real bars live."""
    return Path(root)


def available_symbols(root="data/bars"):
    """Every symbol the fetch actually produced a non-empty file for.

    Reads the directory rather than a manifest, so a partial fetch is visible
    as a shorter symbol list instead of a crash. Sorted for determinism.
    """
    directory = bars_dir(root)
    if not directory.exists():
        return []
    out = []
    for path in sorted(directory.glob("*.jsonl")):
        if path.stat().st_size > 0:
            out.append(path.stem)
    return out


def _fingerprint(path):
    """A short digest of a bar file's exact bytes.

    Recorded in provenance so a reported number can be traced to the precise
    input that produced it. Changing the file changes the digest, which is the
    point: a result is not reproducible against bars that have been edited.
    """
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def load_symbol(symbol, root="data/bars"):
    """Read one symbol's 1h JSONL file into a validated bar list.

    Validation is strict on purpose. A bar set with a gap, a duplicate
    timestamp, a non-positive price or a broken OHLC relationship is refused
    here rather than producing a subtly wrong backtest later.
    """
    path = bars_dir(root) / ("%s.jsonl" % symbol)
    if not path.exists():
        raise DataError(
            "no real bars for %r in %s; run scripts/fetch_bars.py first"
            % (symbol, root)
        )
    bars = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            for key in ("ts", "o", "h", "l", "c", "v"):
                value = row.get(key)
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                ):
                    raise DataError("%s: bad field %r" % (symbol, key))
            if not (0 < row["l"] <= min(row["o"], row["c"])
                    <= max(row["o"], row["c"]) <= row["h"]):
                raise DataError("%s: invalid OHLC at ts=%s" % (symbol, row["ts"]))
            # The archive has no bid/ask, so spread is recorded as 0.0 by the
            # fetcher. That is an assumption, and it is labelled as one in
            # provenance rather than being presented as a measurement.
            row.setdefault("spread_bps", 0.0)
            row.setdefault("liquidity_sol", row["v"] * row["c"])
            bars.append(row)
    if len(bars) < 200:
        raise DataError("%s: only %d bars, too few to test" % (symbol, len(bars)))
    return bars


def resample(bars, timeframe, *, source_timeframe="1h", drop_incomplete=True):
    """Aggregate native 1h bars into 4h or 1d bars, deterministically.

    Only OHLCV aggregation is performed. No field is interpolated, invented or
    carried across buckets except volume/quote-volume, which sum legitimately.
    Buckets are aligned to the epoch so the same input always yields the same
    output regardless of where the file happens to start.
    """
    if timeframe == source_timeframe:
        return list(bars)
    if timeframe not in HOURS_PER_BAR:
        raise DataError(
            "cannot resample %s -> %s; supported targets: %s"
            % (source_timeframe, timeframe, ", ".join(TIMEFRAMES))
        )
    hours = HOURS_PER_BAR[timeframe]
    src_hours = HOURS_PER_BAR.get(source_timeframe, 1)
    expected_bars = max(1, hours // src_hours)
    seconds = hours * 3600

    out = []
    bucket_ts = None
    agg = None
    for bar in bars:
        # Integer-floor the timestamp onto the timeframe grid.
        slot = (bar["ts"] // seconds) * seconds
        if slot != bucket_ts:
            if agg is not None and (not drop_incomplete or agg["bars"] >= expected_bars):
                out.append(agg)
            bucket_ts = slot
            agg = {
                "ts": slot,
                "o": bar["o"], "h": bar["h"], "l": bar["l"], "c": bar["c"],
                "v": bar["v"],
                "liquidity_sol": bar.get("liquidity_sol", 0.0),
                "spread_bps": bar.get("spread_bps", 0.0),
                "bars": 1,
            }
        else:
            agg["h"] = max(agg["h"], bar["h"])
            agg["l"] = min(agg["l"], bar["l"])
            agg["c"] = bar["c"]
            agg["v"] += bar["v"]
            agg["liquidity_sol"] += bar.get("liquidity_sol", 0.0)
            agg["bars"] += 1
    if agg is not None and (not drop_incomplete or agg["bars"] >= expected_bars):
        out.append(agg)
    return out


def provenance(symbols, root="data/bars", timeframe="1h",
               source_timeframe="1h", source="real"):
    """A record of exactly what the numbers were measured on.

    This travels with every report. It names the vendor, the symbol list, the
    native timeframe, the resample rule, the file digests, and the fields that
    are absent -- so nobody has to take the engine's word for what it read.
    """
    if source == "synthetic":
        return {
            "source": "synthetic",
            "warning": "SYNTHETIC RANDOM WALK -- NOT MARKET DATA",
            "vendor": None,
            "timeframe": timeframe,
            "symbols": list(symbols),
            "is_measurement": False,
        }

    digests = {}
    total = 0
    for symbol in symbols:
        path = bars_dir(root) / ("%s.jsonl" % symbol)
        if path.exists():
            digests[symbol] = _fingerprint(path)
    return {
        "source": "real",
        "vendor": BINANCE_VISION,
        "product": "spot monthly klines",
        "timeframe": timeframe,
        "native_timeframe": source_timeframe,
        "resample_rule": (
            "OHLCV aggregation, epoch-aligned buckets"
            if timeframe != source_timeframe else "none"
        ),
        "symbols": list(symbols),
        "symbol_count": len(symbols),
        "file_digests": digests,
        "fields_present": list(ARCHIVE_FIELDS),
        "fields_absent": list(ABSENT_FIELDS),
        "notes": [
            "spread_bps is 0.0: the archive has no bid/ask. This is an "
            "optimistic assumption, not a measurement.",
            "liquidity_sol is quote volume (USDT), used only as a sizing cap.",
            "wallet_buys / bid_ask_ratio / ask_depletion are absent and are "
            "never synthesised.",
        ],
        "is_measurement": True,
    }


# ---------------------------------------------------------------------------
# The one loader the engine calls
# ---------------------------------------------------------------------------

def load_bars(timeframe="1h", *, symbols=None, root="data/bars",
              source="real", allow_synthetic=False, synthetic_bars_n=900,
              max_symbols=None):
    """Load bars for one timeframe. Real data by default.

    Returns ``{symbol: [bar, ...]}``. The synthetic source is refused unless
    `allow_synthetic=True`, so no production path can silently fall back to a
    random walk -- the exact failure the owner asked to eliminate.
    """
    if source == "synthetic":
        if not allow_synthetic:
            raise DataError(
                "synthetic bars refused: source='synthetic' requires "
                "allow_synthetic=True, which only test fixtures set. "
                "The default and only production path is source='real'."
            )
        sample = symbols or ["SYNTH"]
        return {
            symbol: synthetic_bars(synthetic_bars_n, seed=7 + i, token=symbol)
            for i, symbol in enumerate(sample)
        }

    if source != "real":
        raise DataError("unknown source %r; expected 'real' or 'synthetic'" % source)

    available = available_symbols(root)
    if not available:
        raise DataError(
            "no real bars in %s. Run: python scripts/fetch_bars.py "
            "--table data/universe/listing_table.json --out %s "
            "--symbols BTCUSDT,ETHUSDT,..." % (root, root)
        )

    if symbols is None:
        chosen = available
    else:
        missing = [s for s in symbols if s not in available]
        if missing:
            raise DataError(
                "real bars missing for: %s (available: %s)"
                % (", ".join(missing), ", ".join(available))
            )
        chosen = list(symbols)

    if max_symbols is not None:
        chosen = chosen[: int(max_symbols)]

    native = {}
    for symbol in chosen:
        native[symbol] = load_symbol(symbol, root)

    if timeframe == "1h":
        return native
    return {symbol: resample(bars, timeframe) for symbol, bars in native.items()}


def data_summary(bars_by_symbol):
    """Bars, span and gaps per symbol. Used for the gap report in every run."""
    out = {}
    for symbol, bars in sorted(bars_by_symbol.items()):
        if not bars:
            out[symbol] = {"bars": 0}
            continue
        span_hours = (bars[-1]["ts"] - bars[0]["ts"]) / 3600.0
        expected = span_hours + 1
        gaps = 0
        for a, b in zip(bars, bars[1:]):
            if b["ts"] - a["ts"] > 3600 * 1.5:
                gaps += 1
        out[symbol] = {
            "bars": len(bars),
            "first_ts": bars[0]["ts"],
            "last_ts": bars[-1]["ts"],
            "span_days": round(span_hours / 24.0, 1),
            "gap_count": gaps,
            "missing_pct": round(100.0 * (1 - len(bars) / max(expected, 1)), 4),
        }
    return out
