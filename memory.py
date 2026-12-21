"""Persistent research history and tamper-evident append-only holdout ledger.

Defect (e) repair — holdout lock scope.

The original ledger refused any second spend of an OVERLAPPING PERIOD, for any
genome. That is the wrong axis: it means the first genome to reach the holdout
burns that calendar window for every later genome, so the file becomes
unusable after one candidate. The lock is now scoped to (genome, period):

  * A genome may spend a given period at most once. A second spend of the SAME
    period by the SAME genome is refused.
  * A different genome may spend the same period. The period is not burned.
  * A genome may not spend a second, different period: one genome gets one
    holdout look, so it cannot shop for a favourable window.
  * The hash chain still detects tampering: any edited, reordered, inserted or
    deleted record breaks the chain and the store refuses to load.

The genome identity is the SHA-256 of the packaged genome, so two runs of the
same genome are the same genome even across processes.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as out:
        json.dump(value, out, indent=2, sort_keys=True, allow_nan=False)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, path)


class HoldoutRefused(PermissionError):
    """Raised with the exact reason the spend was refused."""

    def __init__(self, reason, genome_id=None, period=None):
        self.reason = reason
        self.genome_id = genome_id
        self.period = period
        msg = "[holdout_lock] " + reason
        if genome_id:
            msg += " genome=%s" % genome_id[:12]
        if period:
            msg += " period=%r..%r" % period
        super().__init__(msg)


class ResearchStore:
    def __init__(self, root="state"):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.history_path = self.root / "research_history.json"
        self.ledger_path = self.root / "holdout_ledger.jsonl"
        self.history = (
            json.loads(self.history_path.read_text()) if self.history_path.exists() else []
        )
        self.ledger = self._read_ledger()

    def _read_ledger(self):
        if not self.ledger_path.exists():
            return []
        prior = "GENESIS"
        out = []
        for lineno, line in enumerate(self.ledger_path.read_text(encoding="utf-8").splitlines(), 1):
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "Holdout ledger integrity failure: line %d is not valid JSON" % lineno
                ) from exc
            record = dict(obj)
            signature = record.pop("record_sha256", None)
            if record.get("previous_sha256") != prior:
                raise ValueError(
                    "Holdout ledger integrity failure: chain broken at line %d" % lineno
                )
            if signature != digest(record):
                raise ValueError(
                    "Holdout ledger integrity failure: record %d digest mismatch" % lineno
                )
            out.append(obj)
            prior = signature
        return out

    def append(self, result):
        self.history.append(result)
        atomic_json(self.history_path, self.history)

    def _genome_id(self, genome):
        if genome is None:
            raise HoldoutRefused("genome identity required to scope the lock")
        return digest(genome)

    def reserve_holdout(self, bars, start, campaign, source, genome=None):
        """Reserve one holdout period for one genome.

        `genome` is the packaged genome dict. Its digest is the lock identity.
        """
        if not campaign or not source:
            raise HoldoutRefused("campaign and data source required")
        if not 0 <= start < len(bars):
            raise HoldoutRefused("bad holdout start")
        genome_id = self._genome_id(genome)

        self.ledger = self._read_ledger()  # never trust stale process memory
        first, last = bars[start]["ts"], bars[-1]["ts"]

        for r in self.ledger:
            same_genome = r.get("genome_id") == genome_id
            overlaps = not (last < r["first_ts"] or first > r["last_ts"])
            if same_genome and overlaps:
                raise HoldoutRefused(
                    "this genome already spent this holdout period",
                    genome_id,
                    (first, last),
                )
            if same_genome and not overlaps:
                raise HoldoutRefused(
                    "this genome already spent a different holdout period; one look per genome",
                    genome_id,
                    (first, last),
                )

        prev = self.ledger[-1]["record_sha256"] if self.ledger else "GENESIS"
        item = {
            "campaign": campaign,
            "source": source,
            "genome_id": genome_id,
            "first_ts": first,
            "last_ts": last,
            "dataset_hash": digest(bars),
            "selection_locked": True,
            "previous_sha256": prev,
        }
        item["record_sha256"] = digest(item)
        # Atomic append on a single-writer process; fsync makes the spend durable
        # before any evaluation is run. Not a substitute for DB-anchored locks.
        fd = os.open(str(self.ledger_path), os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        try:
            row = (json.dumps(item, sort_keys=True, allow_nan=False) + "\n").encode()
            while row:
                n = os.write(fd, row)
                if n <= 0:
                    raise OSError("Unable to commit holdout ledger")
                row = row[n:]
            os.fsync(fd)
        finally:
            os.close(fd)
        self.ledger.append(item)
        return item

    def spent_periods(self):
        return [(r["first_ts"], r["last_ts"]) for r in self.ledger]

    def genome_spends(self, genome):
        gid = self._genome_id(genome)
        return [r for r in self.ledger if r.get("genome_id") == gid]
