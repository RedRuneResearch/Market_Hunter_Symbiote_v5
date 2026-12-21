"""Formally retired signal families, with the evidence that retired them.

WHY THIS MODULE EXISTS
----------------------
`satellite` and `sitting` were left in a half state in v4: they were skipped
when the data could not express them, and reported as a permanent gap. The
owner's instruction is that a half state is not acceptable -- either wire them
to a real data source, or retire them formally with a clear record of why.

They are RETIRED, and this module is the record. The reason is a fact about the
data, not a judgement about the strategies:

    satellite  needs `wallet_buys` -- a list of qualifying wallet purchases
               with a point-in-time quality score. A kline archive contains
               open/high/low/close/volume and nothing about who bought.
    sitting    needs `bid_ask_ratio` and `ask_depletion` -- order-book
               pressure. A kline archive contains no order book at all.

Neither field is synthesised anywhere in this engine, so both families are
0-fires BY CONSTRUCTION. Leaving them in the genome space would mean the search
spends part of every population on genomes that cannot possibly fire, and the
veto rate would then be measuring a data gap while looking like a finding.

WHAT RETIREMENT DOES *NOT* DO
-----------------------------
It does not delete the code. `strategies.py` still implements both families and
their bounds are unchanged, so the day the feeds are bought they can be
re-enabled by removing one entry from `RETIRED` -- no rewrite. Retirement is a
statement about the data available today, and it is reversible by a human
decision, not by the engine.

The retirement is enforced in `proposals/regime_proposal.py` (which will not
sample a retired family) and in `evo/regime_search.py` (which will not breed
one). Both read this module, so there is exactly one list.

No network. No eval. No dynamic import.
"""
from __future__ import annotations

# The fields each family needs, and which of them the kline archive lacks.
REQUIRED_FIELDS = {
    "satellite": ("wallet_buys",),
    "sitting": ("bid_ask_ratio", "ask_depletion"),
}

# The record. Every entry names the family, the missing fields, the reason, and
# what would un-retire it. A reader must be able to see that this is a data
# decision with a known remedy, not a dead end.
RETIRED = {
    "satellite": {
        "family": "satellite",
        "status": "RETIRED",
        "retired_on": "2026-11-07",
        "missing_fields": ["wallet_buys"],
        "reason": (
            "Requires per-wallet purchase events with a point-in-time quality "
            "score. The Binance Vision kline archive contains no wallet data, "
            "so the family is 0-fires by construction rather than tested and "
            "failed."
        ),
        "evidence": (
            "Measured in the v3 self-backtest: 0 fires across the whole legal "
            "parameter box on BTCUSDT and ETHUSDT, 1h and 4h, because "
            "`wallet_buys` is absent from every bar."
        ),
        "unretire_by": (
            "Supply a wallet-flow feed that provides `wallet_buys` with an "
            "as-of quality timestamp. See FEEDS.md for vendors and cost."
        ),
        "reversible": True,
    },
    "sitting": {
        "family": "sitting",
        "status": "RETIRED",
        "retired_on": "2026-11-07",
        "missing_fields": ["bid_ask_ratio", "ask_depletion"],
        "reason": (
            "Requires order-book pressure (bid/ask ratio and ask depletion). "
            "The kline archive contains no order book, so the family is "
            "0-fires by construction."
        ),
        "evidence": (
            "Measured in the v3 self-backtest: 0 fires across the legal "
            "parameter box, because `bid_ask_ratio` and `ask_depletion` are "
            "absent from every bar."
        ),
        "unretire_by": (
            "Supply an L2 order-book feed. See FEEDS.md for vendors and cost."
        ),
        "reversible": True,
    },
}

# The families that remain in the genome space on bar data.
ACTIVE = ("vol_break", "bounce")


class RetiredFamilyError(ValueError):
    """A retired family was requested. Refused by name, never silently skipped."""


def is_retired(family):
    return family in RETIRED


def assert_active(family):
    """Refuse a retired family by name, with the reason attached.

    Called wherever a family is about to be sampled or bred. Raising here is
    what makes retirement a control rather than a comment: a caller cannot
    quietly put a retired family back into a population.
    """
    if family in RETIRED:
        entry = RETIRED[family]
        raise RetiredFamilyError(
            "signal family %r is RETIRED (%s). Missing fields: %s. %s"
            % (family, entry["retired_on"],
               ", ".join(entry["missing_fields"]), entry["unretire_by"])
        )
    return family


def active_families(all_families):
    """Filter a family list down to the active ones, preserving order."""
    return tuple(f for f in all_families if f not in RETIRED)


def report():
    """The retirement record, for a run report or a status command."""
    return {
        "active": list(ACTIVE),
        "retired": {
            name: {
                "missing_fields": entry["missing_fields"],
                "reason": entry["reason"],
                "unretire_by": entry["unretire_by"],
                "reversible": entry["reversible"],
            }
            for name, entry in sorted(RETIRED.items())
        },
        "note": (
            "Retirement is a statement about the data available today, not "
            "about the strategies. The code is intact and the bounds are "
            "unchanged; removing an entry from RETIRED re-enables the family."
        ),
    }
