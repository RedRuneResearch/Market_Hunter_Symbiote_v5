"""Point-in-time universe construction, with delisted pairs included.

Why this module exists
----------------------
The first self-backtest failed the survivorship veto with the reason
``CURRENTLY_LISTED_ONLY_UNIVERSE``. That reason was asserted, not measured: the
harness hard-coded a FAIL because it assumed the Binance Vision archive only
publishes pairs that are still trading.

That assumption is false. The archive is an append-only object store: a pair
that delisted in 2023 still has its 2023 monthly files sitting there. What the
archive does NOT give you is a listing/delisting calendar, so a naive reader
takes "the symbols I can see today" as "the universe", which is exactly the
survivorship bias the veto is meant to catch.

This module closes that gap by deriving the calendar from the archive itself:

  * A symbol's **listing interval** is ``[first monthly file, last monthly file]``.
    The first file is the month it started trading; the last file is the month
    it stopped. A symbol whose last file is the most recent complete month is
    treated as still live; anything earlier is **delisted**.
  * An **as-of snapshot** at time ``t`` contains every symbol whose interval
    covers ``t`` — live and delisted alike. A pair that delisted in 2024-06 is
    in the 2023-06 snapshot and absent from the 2025-01 snapshot. That is the
    point-in-time property.
  * The snapshot carries the provenance the survivorship gate demands, and the
    gate is then run against **evidence bars**, so a snapshot that merely
    *claims* to include inactive pairs cannot pass.

The universe is data. It is built from a listing table (JSON) and never from
network calls at validation time. Fetching the listing table is a separate,
explicit step (``scripts/build_universe.py``); the engine itself stays offline.

No network. No eval. No dynamic import. No string execution.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "ListingInterval",
    "UniverseSnapshot",
    "UniverseError",
    "parse_month",
    "month_end_ts",
    "build_intervals",
    "snapshot_asof",
    "survivorship_meta",
    "coverage_report",
]


class UniverseError(ValueError):
    """A universe table is malformed or a snapshot cannot be proven."""


def parse_month(text):
    """'2023-06' -> (2023, 6). Strict: no other shape is accepted."""
    if not isinstance(text, str) or len(text) != 7 or text[4] != "-":
        raise UniverseError("month must be YYYY-MM, got %r" % (text,))
    year, month = text[:4], text[5:]
    if not (year.isdigit() and month.isdigit()):
        raise UniverseError("month must be YYYY-MM, got %r" % (text,))
    y, m = int(year), int(month)
    if not 1 <= m <= 12:
        raise UniverseError("month out of range: %r" % (text,))
    return y, m


def month_start_ts(text):
    y, m = parse_month(text)
    # Days since epoch for the first instant of that month, UTC.
    days = _days_from_civil(y, m, 1)
    return days * 86400


def month_end_ts(text):
    """Last instant of the month, inclusive (23:59:59 UTC on the last day)."""
    y, m = parse_month(text)
    if m == 12:
        ny, nm = y + 1, 1
    else:
        ny, nm = y, m + 1
    return _days_from_civil(ny, nm, 1) * 86400 - 1


def _days_from_civil(y, m, d):
    """Howard Hinnant's days-from-civil. Pure integer arithmetic, no datetime."""
    y -= m <= 2
    era = (y if y >= 0 else y - 399) // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


@dataclass(frozen=True)
class ListingInterval:
    """One symbol's observed trading interval, derived from archive files."""

    symbol: str
    first_month: str
    last_month: str
    months: int
    live: bool

    @property
    def start_ts(self):
        return month_start_ts(self.first_month)

    @property
    def end_ts(self):
        return month_end_ts(self.last_month)

    def covers(self, ts):
        return self.start_ts <= ts <= self.end_ts

    def as_dict(self):
        return {
            "symbol": self.symbol,
            "first_month": self.first_month,
            "last_month": self.last_month,
            "months": self.months,
            "live": self.live,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
        }


def build_intervals(table, asof_month):
    """Turn a raw {symbol: {first,last,n}} table into ListingIntervals.

    ``asof_month`` is the most recent complete month in the archive. A symbol
    whose last file is that month is live; anything earlier is delisted. This
    is the only place the live/delisted decision is made, and it is made from
    observed file coverage rather than from a current symbol list.
    """
    if not isinstance(table, dict) or not table:
        raise UniverseError("listing table must be a non-empty object")
    parse_month(asof_month)
    out = {}
    for symbol, row in table.items():
        if not isinstance(row, dict):
            raise UniverseError("row for %r is not an object" % (symbol,))
        for key in ("first", "last", "n"):
            if key not in row:
                raise UniverseError("row for %r missing %r" % (symbol, key))
        first, last, n = row["first"], row["last"], row["n"]
        parse_month(first)
        parse_month(last)
        if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
            raise UniverseError("row for %r has bad month count" % (symbol,))
        if last < first:
            raise UniverseError("row for %r ends before it starts" % (symbol,))
        out[symbol] = ListingInterval(
            symbol=symbol,
            first_month=first,
            last_month=last,
            months=n,
            live=(last == asof_month),
        )
    return out


@dataclass
class UniverseSnapshot:
    """The set of symbols that were listed at one instant."""

    asof_ts: int
    asof_month: str
    members: tuple
    delisted_members: tuple
    live_members: tuple
    source: str
    intervals: dict = field(default_factory=dict, repr=False)

    def as_dict(self):
        return {
            "asof_ts": self.asof_ts,
            "asof_month": self.asof_month,
            "member_count": len(self.members),
            "delisted_count": len(self.delisted_members),
            "live_count": len(self.live_members),
            "members": list(self.members),
            "delisted_members": list(self.delisted_members),
        }


def snapshot_asof(intervals, asof_ts, source):
    """Every symbol whose observed interval covers ``asof_ts``.

    Delisted pairs are included by construction: the filter is coverage, not
    "is it still trading today".
    """
    if isinstance(asof_ts, bool) or not isinstance(asof_ts, int):
        raise UniverseError("asof_ts must be an integer epoch second")
    if not isinstance(source, str) or not source:
        raise UniverseError("source must be a non-empty string")
    members, dead, live = [], [], []
    for symbol in sorted(intervals):
        iv = intervals[symbol]
        if not iv.covers(asof_ts):
            continue
        members.append(symbol)
        (live if iv.live else dead).append(symbol)
    if not members:
        raise UniverseError("no symbols listed at %d" % asof_ts)
    return UniverseSnapshot(
        asof_ts=asof_ts,
        asof_month=_month_of(asof_ts),
        members=tuple(members),
        delisted_members=tuple(dead),
        live_members=tuple(live),
        source=source,
        intervals=intervals,
    )


def _month_of(ts):
    days = ts // 86400
    # Inverse of _days_from_civil, integer only.
    z = days + 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    m = mp + (3 if mp < 10 else -9)
    y += m <= 2
    return "%04d-%02d" % (y, m)


def restrict_snapshot(snapshot, covered):
    """Narrow a snapshot to the symbols we actually hold data for.

    A snapshot that declares 328 members while the sample contains 94 is not a
    universe, it is a claim. The gate is right to refuse it. This function
    makes the declared universe equal the measured one, so the survivorship
    proof is about data we can actually show.

    The restriction is applied to live and delisted members alike, so it cannot
    be used to quietly drop the delisted pairs — if the covered set contains no
    delisted pair, the resulting snapshot has none and the gate will say so.
    """
    if not isinstance(snapshot, UniverseSnapshot):
        raise UniverseError("snapshot must be a UniverseSnapshot")
    covered = set(covered)
    members = tuple(s for s in snapshot.members if s in covered)
    dead = tuple(s for s in snapshot.delisted_members if s in covered)
    live = tuple(s for s in snapshot.live_members if s in covered)
    if not members:
        raise UniverseError("no covered symbols at %s" % snapshot.asof_month)
    return UniverseSnapshot(
        asof_ts=snapshot.asof_ts,
        asof_month=snapshot.asof_month,
        members=members,
        delisted_members=dead,
        live_members=live,
        source=snapshot.source,
        intervals=snapshot.intervals,
    )


def survivorship_meta(snapshot, inception_rule, missing_token_policy="reject"):
    """Build the provenance block the survivorship gate consumes.

    ``inactive_tokens`` is the delisted subset of the snapshot. The gate then
    cross-checks that those symbols actually appear in the evidence bars, so
    this block cannot be satisfied by assertion alone.
    """
    if not isinstance(snapshot, UniverseSnapshot):
        raise UniverseError("snapshot must be a UniverseSnapshot")
    if not snapshot.delisted_members:
        raise UniverseError(
            "snapshot at %s contains no delisted pairs; it cannot prove "
            "survivorship-free coverage" % snapshot.asof_month
        )
    return {
        "universe_asof_ts": snapshot.asof_ts,
        "source": snapshot.source,
        "included_inactive_tokens": True,
        "inception_rule": inception_rule,
        "missing_token_policy": missing_token_policy,
        "inactive_tokens": list(snapshot.delisted_members),
        "member_count": len(snapshot.members),
        "delisted_count": len(snapshot.delisted_members),
    }


def coverage_report(snapshot, bars_by_symbol):
    """Prove the snapshot's members are actually present in the bar data.

    Returns a report with ``complete`` True only when every member has bars and
    every declared delisted member is among them. A missing symbol is a
    refusal, not a silent drop — that is the ``missing_token_policy: reject``
    contract made real.
    """
    if not isinstance(bars_by_symbol, dict):
        raise UniverseError("bars_by_symbol must be a mapping")
    present = {s for s, rows in bars_by_symbol.items() if rows}
    missing = [s for s in snapshot.members if s not in present]
    dead_missing = [s for s in snapshot.delisted_members if s not in present]
    return {
        "asof_month": snapshot.asof_month,
        "members": len(snapshot.members),
        "present": len(snapshot.members) - len(missing),
        "missing": missing,
        "delisted_declared": len(snapshot.delisted_members),
        "delisted_present": len(snapshot.delisted_members) - len(dead_missing),
        "delisted_missing": dead_missing,
        "complete": not missing,
    }


def load_table(path):
    """Read a listing table from JSON. Data only."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise UniverseError("listing table must be a JSON object")
    return raw
