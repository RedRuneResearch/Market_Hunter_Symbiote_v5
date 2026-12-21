"""Download real Binance Vision 1h klines for a point-in-time universe.

This is the ONLY network step in the whole pipeline, and it is deliberately
outside the engine: the engine never fetches. Run it once, keep the bars, and
every later run is offline and reproducible.

Usage:
    python scripts/fetch_bars.py --table data/universe/listing_table.json \
        --out data/bars --symbols BTCUSDT,ETHUSDT,WAVESUSDT,...

Bars are written as JSONL, one file per symbol, in the engine's native bar
shape (ts, o, h, l, c, v, liquidity_sol, spread_bps). Fields the archive does
not contain are set to explicit, documented sentinels rather than invented
values:

  * ``liquidity_sol``  <- quote volume (USDT) of the bar. The engine's sizing
    cap uses it as a liquidity proxy; it is a real number from the archive.
  * ``spread_bps``     <- 0.0. The archive has no bid/ask. Zero is the
    optimistic assumption and is recorded as such in the bar provenance.
  * ``wallet_buys``    <- absent. Not synthesised.
  * ``bid_ask_ratio``  <- absent. Not synthesised.
  * ``ask_depletion``  <- absent. Not synthesised.

Absent fields stay absent so a signal family that needs them cannot silently
fire on fabricated data.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision"
PREFIX = "data/spot/monthly/klines"


def to_seconds(raw):
    """Normalise an epoch integer of unknown scale to whole seconds.

    WHY THIS EXISTS (defect found 2026-11-07)
    ----------------------------------------
    Binance Vision changed the open_time column's scale from milliseconds to
    MICROSECONDS starting with the 2025-01 archives. The original fetcher did
    `int(raw) // 1000`, which is correct only for milliseconds; applied to a
    microsecond value it returns milliseconds, i.e. a timestamp 1000x too
    large. That silently corrupted 16,056 of BTCUSDT's 80,581 bars (everything
    from 2025-01 onward), which made every gap report wrong and made the series
    non-chronological.

    The fix is to infer the scale from the magnitude rather than assume it:

        10 digits  -> seconds      (1 700 000 000)
        13 digits  -> milliseconds (1 700 000 000 000)
        16 digits  -> microseconds (1 700 000 000 000 000)

    Anything that does not look like a plausible epoch is refused, because a
    silently misinterpreted timestamp is worse than a failed fetch.
    """
    value = int(raw)
    if value >= 10 ** 15:      # microseconds
        return value // 1_000_000
    if value >= 10 ** 12:      # milliseconds
        return value // 1_000
    if value >= 10 ** 9:       # seconds
        return value
    raise ValueError("implausible epoch value %r" % (raw,))


def month_range(first, last):
    y, m = int(first[:4]), int(first[5:])
    ly, lm = int(last[:4]), int(last[5:])
    out = []
    while (y, m) <= (ly, lm):
        out.append("%04d-%02d" % (y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def fetch_month(symbol, month, timeout=60):
    url = "%s/%s/%s/1h/%s-1h-%s.zip" % (BASE, PREFIX, symbol, symbol, month)
    try:
        raw = urllib.request.urlopen(url, timeout=timeout).read()
    except Exception as exc:  # a missing month is data, not a crash
        return month, None, str(exc)
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        name = zf.namelist()[0]
        text = zf.read(name).decode("utf-8")
    rows = []
    for rec in csv.reader(io.StringIO(text)):
        if not rec or not rec[0].strip():
            continue
        # Binance kline columns:
        # 0 open_time(ms) 1 open 2 high 3 low 4 close 5 volume
        # 6 close_time 7 quote_volume 8 trades ...
        # Infer the epoch scale instead of assuming milliseconds: the archive
        # switched to microseconds from 2025-01. See `to_seconds`.
        ts = to_seconds(rec[0])
        o, h, l, c = (float(rec[i]) for i in (1, 2, 3, 4))
        v = float(rec[5])
        qv = float(rec[7])
        if not (0 < l <= min(o, c) <= max(o, c) <= h):
            continue
        rows.append(
            {
                "ts": ts,
                "o": o,
                "h": h,
                "l": l,
                "c": c,
                "v": v,
                "liquidity_sol": qv,
                "spread_bps": 0.0,
            }
        )
    return month, rows, None


def fetch_symbol(symbol, first, last, out_dir, workers=8):
    months = month_range(first, last)
    rows, missing = [], []
    with ThreadPoolExecutor(workers) as ex:
        for month, got, err in ex.map(lambda m: fetch_month(symbol, m), months):
            if got is None:
                missing.append({"month": month, "error": err})
            else:
                rows.extend(got)
    rows.sort(key=lambda r: r["ts"])
    # Strict chronology and de-duplication: the archive can repeat a boundary bar.
    dedup, seen = [], set()
    for r in rows:
        if r["ts"] in seen:
            continue
        seen.add(r["ts"])
        dedup.append(r)
    path = Path(out_dir) / ("%s.jsonl" % symbol)
    with path.open("w", encoding="utf-8") as fh:
        for r in dedup:
            fh.write(json.dumps(r, separators=(",", ":")) + "\n")
    return {
        "symbol": symbol,
        "months_requested": len(months),
        "months_missing": len(missing),
        "missing": missing[:5],
        "bars": len(dedup),
        "first_ts": dedup[0]["ts"] if dedup else None,
        "last_ts": dedup[-1]["ts"] if dedup else None,
        "path": str(path),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--symbols", required=True)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args(argv)

    table = json.loads(Path(args.table).read_text())
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    wanted = [s.strip() for s in args.symbols.split(",") if s.strip()]

    report = []
    for sym in wanted:
        if sym not in table:
            report.append({"symbol": sym, "error": "not in listing table"})
            continue
        row = table[sym]
        r = fetch_symbol(sym, row["first"], row["last"], out_dir, args.workers)
        report.append(r)
        print(
            "%-16s %5d bars  %d/%d months  %s"
            % (sym, r["bars"], r["months_requested"] - r["months_missing"],
               r["months_requested"], "OK" if r["bars"] else "EMPTY"),
            flush=True,
        )
    (out_dir / "_fetch_report.json").write_text(json.dumps(report, indent=1))
    total = sum(r.get("bars", 0) for r in report)
    print("TOTAL %d bars across %d symbols" % (total, len(report)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
