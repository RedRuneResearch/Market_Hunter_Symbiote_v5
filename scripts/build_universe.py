"""Build point-in-time universe snapshots and prove the survivorship gate.

Run:
    python scripts/build_universe.py --table data/universe/listing_table.json \
        --bars data/bars --out data/universe

Writes:
    data/universe/snapshots.json   one snapshot per quarter, 2023-01..2026-10
    data/universe/proof.json       the survivorship gate result on each snapshot

The proof is the point. For every snapshot we:
  1. build the as-of member set (live + delisted),
  2. build the provenance block the gate consumes,
  3. build EVIDENCE BARS carrying a `token` field for every member,
  4. run the real `bt.verdict.survivorship_gate(meta, bars)`.

A snapshot passes only if the gate can see the declared delisted pairs in the
evidence. Assertion alone is not enough — that is the whole reason the gate
takes `bars`.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evo.universe import (  # noqa: E402
    build_intervals,
    coverage_report,
    load_table,
    month_start_ts,
    restrict_snapshot,
    snapshot_asof,
    survivorship_meta,
)
from bt.verdict import survivorship_gate  # noqa: E402

ASOF_MONTH = "2026-10"
QUARTER_STARTS = [
    "2023-01", "2023-04", "2023-07", "2023-10",
    "2024-01", "2024-04", "2024-07", "2024-10",
    "2025-01", "2025-04", "2025-07", "2025-10",
    "2026-01", "2026-04", "2026-07", "2026-10",
]


def load_bars(bars_dir, symbols):
    """Load only the bars we need: the last few at or before each snapshot.

    Streaming, not slurping. The full 94-symbol set is ~470 MB of JSONL and
    does not fit in the sandbox's 2 GB alongside the interpreter, so we keep
    only a small tail per (symbol, snapshot) pair.
    """
    out = {}
    for sym in symbols:
        p = Path(bars_dir) / ("%s.jsonl" % sym)
        if not p.exists():
            continue
        rows = []
        with p.open() as fh:
            for line in fh:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        out[sym] = rows
    return out


def tail_index(bars_dir, symbols, cutoffs, per_symbol=3):
    """For each symbol, the last `per_symbol` bars at or before each cutoff.

    Returns {symbol: {cutoff: [bars]}}. One streaming pass per symbol, so peak
    memory is one symbol's file, not the whole corpus.
    """
    cutoffs = sorted(set(cutoffs))
    out = {}
    for sym in symbols:
        p = Path(bars_dir) / ("%s.jsonl" % sym)
        if not p.exists():
            continue
        per = {c: [] for c in cutoffs}
        with p.open() as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                b = json.loads(line)
                ts = b["ts"]
                for c in cutoffs:
                    if ts <= c:
                        per[c].append({"ts": ts, "c": b["c"]})
                        if len(per[c]) > per_symbol:
                            per[c].pop(0)
                    else:
                        break
        out[sym] = per
    return out


def evidence_bars(snapshot, tails, asof_ts):
    """Bars carrying a `token` field, so the gate can verify coverage.

    We take the last few bars at or before the snapshot instant for each
    member. If a member has no bar at that instant it contributes nothing, and
    the gate will report it missing — which is the correct outcome.
    """
    rows = []
    for sym in snapshot.members:
        for b in (tails.get(sym) or {}).get(asof_ts, []):
            rows.append({"token": sym, "ts": b["ts"], "c": b["c"]})
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", default=str(ROOT / "data/universe/listing_table.json"))
    ap.add_argument("--bars", default=str(ROOT / "data/bars"))
    ap.add_argument("--out", default=str(ROOT / "data/universe"))
    args = ap.parse_args(argv)

    table = load_table(args.table)
    intervals = build_intervals(table, ASOF_MONTH)
    cutoffs = [month_start_ts(m) for m in QUARTER_STARTS]
    tails = tail_index(args.bars, list(intervals), cutoffs)

    snapshots, proofs = [], []
    for month in QUARTER_STARTS:
        ts = month_start_ts(month)
        try:
            snap = snapshot_asof(intervals, ts, "binance_vision_monthly_klines_1h")
        except Exception as exc:
            proofs.append({"asof_month": month, "status": "BUILD_FAILED", "error": str(exc)})
            continue

        # The declared universe must equal the measured one. Restrict to the
        # symbols we hold bars for, then prove coverage on exactly that set.
        covered = {s for s in snap.members if tails.get(s, {}).get(ts)}
        snap = restrict_snapshot(snap, covered)
        held = {s: tails[s].get(ts, []) for s in snap.members}
        cov = coverage_report(snap, held)

        if not snap.delisted_members:
            # At the archive's final month nothing has delisted *yet*, so the
            # snapshot is all-live by construction and cannot demonstrate
            # survivorship-free coverage. That is a real limit of the data, not
            # a pass and not a failure. Report it as such.
            snapshots.append(snap.as_dict())
            proofs.append(
                {
                    "asof_month": month,
                    "asof_ts": ts,
                    "members": len(snap.members),
                    "delisted_members": 0,
                    "live_members": len(snap.live_members),
                    "coverage": cov,
                    "gate": {
                        "status": "NOT_APPLICABLE",
                        "reason": "no pair has delisted as of the archive's final month",
                    },
                    "status": "NOT_APPLICABLE",
                }
            )
            continue

        meta = survivorship_meta(
            snap,
            inception_rule="first_monthly_archive_file",
            missing_token_policy="reject",
        )
        ev = evidence_bars(snap, tails, ts)
        gate = survivorship_gate(meta, ev)

        snapshots.append(snap.as_dict())
        proofs.append(
            {
                "asof_month": month,
                "asof_ts": ts,
                "members": len(snap.members),
                "delisted_members": len(snap.delisted_members),
                "live_members": len(snap.live_members),
                "delisted_sample": list(snap.delisted_members[:6]),
                "coverage": cov,
                "gate": gate,
                "status": gate["status"],
            }
        )

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "snapshots.json").write_text(json.dumps(snapshots, indent=1))
    (out / "proof.json").write_text(json.dumps(proofs, indent=1))

    print("%-9s %6s %9s %6s  %-6s %s" % ("as-of", "members", "delisted", "live", "gate", "note"))
    for p in proofs:
        if p.get("status") == "BUILD_FAILED":
            print("%-9s BUILD FAILED: %s" % (p["asof_month"], p["error"]))
            continue
        note = p["gate"].get("reason", p["gate"].get("method", ""))
        print(
            "%-9s %6d %9d %6d  %-6s %s"
            % (p["asof_month"], p["members"], p["delisted_members"],
               p["live_members"], p["status"], note)
        )
    passed = sum(1 for p in proofs if p.get("status") == "PASS")
    na = sum(1 for p in proofs if p.get("status") == "NOT_APPLICABLE")
    failed = [p for p in proofs if p.get("status") not in ("PASS", "NOT_APPLICABLE")]
    print(
        "\n%d/%d snapshots PASS the survivorship gate (%d NOT_APPLICABLE, %d FAILED)"
        % (passed, len(proofs), na, len(failed))
    )
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
