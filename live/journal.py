"""Trade journal: log the desk's actual trades, idempotently.

The desk writes trades; the engine reads them. The journal is append-only
JSONL, and ingestion is idempotent on `trade_id`, so re-reading a file does not
double-count a trade.

No network. No eval. No dynamic import. The journal is data.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

REQUIRED_FIELDS = (
    "trade_id",
    "strategy_id",
    "entry_ts",
    "exit_ts",
    "net_return",
    "regime_id",
)


class JournalError(ValueError):
    """A trade record is malformed. Refuse it, never guess."""


def _validate_trade(trade):
    if not isinstance(trade, dict):
        raise JournalError("trade must be an object")
    for field in REQUIRED_FIELDS:
        if field not in trade:
            raise JournalError("trade missing field: " + field)
    if not isinstance(trade["trade_id"], str) or not trade["trade_id"]:
        raise JournalError("trade_id must be a non-empty string")
    if not isinstance(trade["strategy_id"], str) or not trade["strategy_id"]:
        raise JournalError("strategy_id must be a non-empty string")
    for field in ("entry_ts", "exit_ts"):
        v = trade[field]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise JournalError("%s must be a finite number" % field)
    if trade["exit_ts"] <= trade["entry_ts"]:
        raise JournalError("exit_ts must be after entry_ts")
    v = trade["net_return"]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < -1:
        raise JournalError("net_return must be a finite number >= -1")
    if not isinstance(trade["regime_id"], str) or not trade["regime_id"]:
        raise JournalError("regime_id must be a non-empty string")
    return True


class TradeJournal:
    """Append-only journal of the desk's actual trades."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.trades = []
        self._seen = set()
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                trade = json.loads(line)
                self.trades.append(trade)
                self._seen.add(trade["trade_id"])

    def append(self, trade):
        """Append one trade. Idempotent on trade_id. Returns True if new."""
        _validate_trade(trade)
        if trade["trade_id"] in self._seen:
            return False
        with self.path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(trade, sort_keys=True, allow_nan=False) + "\n")
            out.flush()
            os.fsync(out.fileno())
        self.trades.append(trade)
        self._seen.add(trade["trade_id"])
        return True

    def ingest(self, path):
        """Ingest a JSONL file of trades. Returns (new, skipped)."""
        new = skipped = 0
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            trade = json.loads(line)
            if self.append(trade):
                new += 1
            else:
                skipped += 1
        return new, skipped

    def by_strategy(self):
        out = {}
        for t in self.trades:
            out.setdefault(t["strategy_id"], []).append(t)
        return out

    def by_regime(self):
        out = {}
        for t in self.trades:
            out.setdefault(t["regime_id"], []).append(t)
        return out

    def summary(self):
        return {
            "trades": len(self.trades),
            "strategies": len(self.by_strategy()),
            "regimes": len(self.by_regime()),
        }
