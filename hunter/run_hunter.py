"""CLI entrypoint for Symbiote v5 Market Hunter (offline research only)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hunter.data_feeds import MAJORS
from hunter.scanner import MarketHunter


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Symbiote v5 Market Hunter (offline research only).")
    parser.add_argument("--refresh-data", action="store_true", help="Re-download Binance UM Futures cache")
    parser.add_argument("--no-fetch", action="store_true", help="Use cached futures data only (skip network)")
    parser.add_argument("--symbols", type=str, default="", help="Comma-separated subset of symbols (default: all 22 majors)")
    parser.add_argument("--output-dir", type=str, default="", help="Output directory for mispricings.md and trials.csv")
    parser.add_argument("--exclusions-path", type=str, default="", help="Path to regime_exclusions.json")
    parser.add_argument("--append-trials", action="store_true", help="Append to existing trials.csv instead of overwriting")
    args = parser.parse_args(argv)

    syms = tuple(s.strip().upper() for s in args.symbols.split(",") if s.strip()) if args.symbols else MAJORS
    hunter = MarketHunter(
        exclusions_path=args.exclusions_path or None,
    )
    summary = hunter.run(
        symbols=syms,
        refresh_data=args.refresh_data,
        fetch_futures=not args.no_fetch,
        reports_dir=args.output_dir or None,
        append_trials=args.append_trials,
    )
    print(f"Market Hunter complete: {len(summary['results'])} trials logged")
    print(f"  IS survivors  : {len(summary['survivors'])}")
    print(f"  OOS confirmed : {len(summary['oos_confirmed'])}")
    print(f"  Dead ends     : {len(summary['dead_ends'])}")
    print(f"  Report        : {summary['report_path']}")
    print(f"  Trials CSV    : {summary['trials_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
