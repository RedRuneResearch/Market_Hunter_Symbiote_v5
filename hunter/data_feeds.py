"""Public Binance spot + UM Futures data loader and local cache for Market Hunter.

Offline research ONLY:
- Loads existing 2020-2026 Binance 5m spot klines from /workspace/quant/regime_long/data5m/*.npy
  (22 top-25 majors) and resamples to 1h / 4h / 1d UTC-aligned closed bars.
- Pulls real public Binance UM Futures historical archives from data.binance.vision:
    * Monthly funding rates:
      https://data.binance.vision/data/futures/um/monthly/fundingRate/{PERP}/{PERP}-fundingRate-{YYYY}-{MM}.zip
    * Monthly 1h perp klines:
      https://data.binance.vision/data/futures/um/monthly/klines/{PERP}/1h/{PERP}-1h-{YYYY}-{MM}.zip
    * Daily 1h perp klines for the partial current month (Dec 2026):
      https://data.binance.vision/data/futures/um/daily/klines/{PERP}/1h/{PERP}-1h-{YYYY}-{MM}-{DD}.zip
- Caches parsed NumPy arrays and exact source provenance (URLs, UTC timestamps,
  row counts, scale factors) in /workspace/quant/symbiote_v5_patched/hunter/cache/.
- Never fabricates data. Never uses API keys or touches wallets.
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import io
import json
import os
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Iterable

import numpy as np

from hunter.regime_6label import label_6_causal, resample_ohlcv

DEFAULT_SPOT_DIR = Path("/workspace/quant/regime_long/data5m")
DEFAULT_CACHE_DIR = Path(__file__).resolve().parent / "cache"

MAJORS = (
    "ADA", "AVAX", "BCH", "BNB", "BTC", "DOGE", "ETH", "GRAM",
    "HBAR", "HYPE", "LINK", "LTC", "NEAR", "SHIB", "SOL", "SUI",
    "TAO", "TRX", "UNI", "XLM", "XRP", "ZEC",
)

# Binance UM Futures symbol name and price divisor relative to spot quote price.
# 1000SHIBUSDT quotes 1,000 SHIB per contract, so perp_price / 1000.0 == spot price.
PERP_MAP: dict[str, tuple[str, float]] = {
    sym: ("1000SHIBUSDT", 1000.0) if sym == "SHIB" else (f"{sym}USDT", 1.0)
    for sym in MAJORS
}

VISION_BASE = "https://data.binance.vision/data/futures/um"


def _utc_iso(ts_sec: int | float | None) -> str | None:
    if ts_sec is None:
        return None
    return dt.datetime.fromtimestamp(int(ts_sec), tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ym_range(start_ts: int, end_ts: int) -> list[tuple[int, int]]:
    s = dt.datetime.fromtimestamp(start_ts, tz=dt.timezone.utc)
    e = dt.datetime.fromtimestamp(end_ts, tz=dt.timezone.utc)
    y, m = s.year, s.month
    out: list[tuple[int, int]] = []
    while (y, m) <= (e.year, e.month):
        out.append((y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def _http_get_bytes(url: str, timeout: float = 15.0, retries: int = 3) -> bytes | None:
    """Download URL bytes with polite retry on transient errors; return None on 404."""
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "SymbioteMarketHunter/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status == 200:
                    return resp.read()
                return None
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 403):
                return None
            if attempt + 1 < retries:
                time.sleep(0.5 * (2 ** attempt))
        except Exception:
            if attempt + 1 < retries:
                time.sleep(0.5 * (2 ** attempt))
    return None


def _parse_funding_zip(raw: bytes) -> list[tuple[int, float, float]]:
    """Return list of (ts_sec, interval_hours, funding_rate)."""
    rows: list[tuple[int, float, float]] = []
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for name in zf.namelist():
            if not name.endswith(".csv"):
                continue
            text = zf.read(name).decode("utf-8", errors="ignore")
            for line in text.splitlines():
                parts = line.strip().split(",")
                if len(parts) < 3:
                    continue
                if not parts[0] or not parts[0][0].isdigit():
                    continue
                try:
                    ts_ms = int(parts[0])
                    interval_h = float(parts[1]) if parts[1] else 8.0
                    rate = float(parts[2])
                    ts_sec = ts_ms // 1000 if ts_ms > 10_000_000_000 else ts_ms
                    # Snap to nearest hour boundary if millisecond drift exists (e.g., +1ms)
                    ts_sec = int(round(ts_sec / 3600.0)) * 3600
                    rows.append((ts_sec, interval_h, rate))
                except ValueError:
                    continue
    return rows


def _parse_klines_zip(raw: bytes, price_scale: float = 1.0) -> list[tuple[int, float, float, float, float, float, float]]:
    """Return list of (ts_sec, o, h, l, c, v, qv) scaled to spot price units."""
    rows: list[tuple[int, float, float, float, float, float, float]] = []
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for name in zf.namelist():
            if not name.endswith(".csv"):
                continue
            text = zf.read(name).decode("utf-8", errors="ignore")
            for line in text.splitlines():
                parts = line.strip().split(",")
                if len(parts) < 8:
                    continue
                if not parts[0] or not parts[0][0].isdigit():
                    continue
                try:
                    ts_ms = int(parts[0])
                    ts_sec = ts_ms // 1000 if ts_ms > 10_000_000_000 else ts_ms
                    o = float(parts[1]) / price_scale
                    h = float(parts[2]) / price_scale
                    l = float(parts[3]) / price_scale
                    c = float(parts[4]) / price_scale
                    v = float(parts[5]) * price_scale
                    qv = float(parts[7])
                    rows.append((ts_sec, o, h, l, c, v, qv))
                except ValueError:
                    continue
    return rows


class DataFeedManager:
    """Manages local spot 5m->1h/4h/1d bars and cached Binance UM Futures feeds."""

    def __init__(
        self,
        spot_dir: Path | str = DEFAULT_SPOT_DIR,
        cache_dir: Path | str = DEFAULT_CACHE_DIR,
    ) -> None:
        self.spot_dir = Path(spot_dir)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.cache_dir / "manifest.json"
        self.manifest: dict = self._load_manifest()

    def _load_manifest(self) -> dict:
        if self.manifest_path.exists():
            return json.loads(self.manifest_path.read_text(encoding="utf-8"))
        return {"schema": "hunter_cache/1", "updated_utc": None, "symbols": {}}

    def _save_manifest(self) -> None:
        self.manifest["updated_utc"] = _utc_iso(time.time())
        tmp = self.manifest_path.with_name("manifest.json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(self.manifest, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.manifest_path)

    def load_spot_5m(self, sym: str) -> dict[str, np.ndarray]:
        p = self.spot_dir / f"{sym}.npy"
        if not p.exists():
            raise FileNotFoundError(f"Missing spot 5m file: {p}")
        a = np.load(p)
        return {
            "ts": a[:, 0].astype(np.int64),
            "o": a[:, 1].astype(np.float64),
            "h": a[:, 2].astype(np.float64),
            "l": a[:, 3].astype(np.float64),
            "c": a[:, 4].astype(np.float64),
            "v": a[:, 5].astype(np.float64),
            "qv": a[:, 6].astype(np.float64),
        }

    def load_spot_1h_with_regimes(self, sym: str, refresh: bool = False) -> tuple[dict[str, np.ndarray], np.ndarray]:
        """Load cached 1h spot bars + 6-label causal regime IDs (or compute from 5m)."""
        bar_path = self.cache_dir / f"spot1h_{sym}.npy"
        lbl_path = self.cache_dir / f"regime6_{sym}.npy"
        if not refresh and bar_path.exists() and lbl_path.exists():
            arr = np.load(bar_path)
            labels = np.load(lbl_path)
            bars = {
                "ts": arr[:, 0].astype(np.int64),
                "o": arr[:, 1],
                "h": arr[:, 2],
                "l": arr[:, 3],
                "c": arr[:, 4],
                "v": arr[:, 5],
                "qv": arr[:, 6],
            }
            return bars, labels

        m5 = self.load_spot_5m(sym)
        h1 = resample_ohlcv(m5, 3600)
        h4 = resample_ohlcv(m5, 14400)
        labels = label_6_causal(h1, h4)
        arr = np.column_stack([h1["ts"], h1["o"], h1["h"], h1["l"], h1["c"], h1["v"], h1["qv"]])
        np.save(bar_path, arr)
        np.save(lbl_path, labels)

        entry = self.manifest["symbols"].setdefault(sym, {})
        entry["spot_1h"] = {
            "source": str(self.spot_dir / f"{sym}.npy"),
            "bars": int(len(h1["ts"])),
            "start_ts": int(h1["ts"][0]) if len(h1["ts"]) else None,
            "end_ts": int(h1["ts"][-1]) if len(h1["ts"]) else None,
            "start_utc": _utc_iso(int(h1["ts"][0])) if len(h1["ts"]) else None,
            "end_utc": _utc_iso(int(h1["ts"][-1])) if len(h1["ts"]) else None,
        }
        return h1, labels

    def sync_futures_symbol(
        self,
        sym: str,
        start_ts: int,
        end_ts: int,
        refresh: bool = False,
        max_workers: int = 8,
    ) -> dict:
        """Download and cache Binance UM Futures fundingRate + 1h perp klines for sym."""
        fr_path = self.cache_dir / f"funding_{sym}.npy"
        pk_path = self.cache_dir / f"perp1h_{sym}.npy"
        perp_sym, price_scale = PERP_MAP.get(sym, (f"{sym}USDT", 1.0))

        if not refresh and fr_path.exists() and pk_path.exists() and sym in self.manifest["symbols"]:
            meta = self.manifest["symbols"][sym]
            if "funding" in meta and "perp_1h" in meta:
                return meta

        months = _ym_range(start_ts, end_ts)
        # Monthly zips exist up through previous completed month (e.g. 2026-11).
        # Daily zips fill Dec 2026 for perp 1h klines.
        now_utc = dt.datetime.now(tz=dt.timezone.utc)
        monthly_list = [(y, m) for (y, m) in months if (y, m) < (now_utc.year, now_utc.month)]

        fr_urls = [
            f"{VISION_BASE}/monthly/fundingRate/{perp_sym}/{perp_sym}-fundingRate-{y:04d}-{m:02d}.zip"
            for (y, m) in monthly_list
        ]
        kl_urls = [
            f"{VISION_BASE}/monthly/klines/{perp_sym}/1h/{perp_sym}-1h-{y:04d}-{m:02d}.zip"
            for (y, m) in monthly_list
        ]
        # Add daily Dec 2026 perp 1h klines up to end_ts
        end_dt = dt.datetime.fromtimestamp(end_ts, tz=dt.timezone.utc)
        if (end_dt.year, end_dt.month) == (now_utc.year, now_utc.month):
            for day in range(1, end_dt.day + 1):
                kl_urls.append(
                    f"{VISION_BASE}/daily/klines/{perp_sym}/1h/{perp_sym}-1h-{end_dt.year:04d}-{end_dt.month:02d}-{day:02d}.zip"
                )

        fr_rows: list[tuple[int, float, float]] = []
        fr_ok_urls: list[str] = []
        kl_rows: list[tuple[int, float, float, float, float, float, float]] = []
        kl_ok_urls: list[str] = []

        def _fetch_fr(u: str):
            b = _http_get_bytes(u)
            return u, (_parse_funding_zip(b) if b else None)

        def _fetch_kl(u: str):
            b = _http_get_bytes(u)
            return u, (_parse_klines_zip(b, price_scale=price_scale) if b else None)

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
            for u, rows in pool.map(_fetch_fr, fr_urls):
                if rows:
                    fr_ok_urls.append(u)
                    fr_rows.extend(rows)
            for u, rows in pool.map(_fetch_kl, kl_urls):
                if rows:
                    kl_ok_urls.append(u)
                    kl_rows.extend(rows)

        # Deduplicate & sort by timestamp ascending
        fr_dict = {r[0]: r for r in fr_rows}
        fr_sorted = [fr_dict[k] for k in sorted(fr_dict)]
        fr_arr = (
            np.array(fr_sorted, dtype=np.float64)
            if fr_sorted
            else np.empty((0, 3), dtype=np.float64)
        )
        np.save(fr_path, fr_arr)

        kl_dict = {r[0]: r for r in kl_rows}
        kl_sorted = [kl_dict[k] for k in sorted(kl_dict)]
        kl_arr = (
            np.array(kl_sorted, dtype=np.float64)
            if kl_sorted
            else np.empty((0, 7), dtype=np.float64)
        )
        np.save(pk_path, kl_arr)

        entry = self.manifest["symbols"].setdefault(sym, {})
        entry["perp_symbol"] = perp_sym
        entry["perp_price_scale"] = price_scale
        entry["funding"] = {
            "source_template": f"{VISION_BASE}/monthly/fundingRate/{perp_sym}/{perp_sym}-fundingRate-YYYY-MM.zip",
            "files_fetched": len(fr_ok_urls),
            "first_url": fr_ok_urls[0] if fr_ok_urls else None,
            "last_url": fr_ok_urls[-1] if fr_ok_urls else None,
            "events": int(len(fr_arr)),
            "start_ts": int(fr_arr[0, 0]) if len(fr_arr) else None,
            "end_ts": int(fr_arr[-1, 0]) if len(fr_arr) else None,
            "start_utc": _utc_iso(int(fr_arr[0, 0])) if len(fr_arr) else None,
            "end_utc": _utc_iso(int(fr_arr[-1, 0])) if len(fr_arr) else None,
        }
        entry["perp_1h"] = {
            "source_template": f"{VISION_BASE}/monthly/klines/{perp_sym}/1h/{perp_sym}-1h-YYYY-MM.zip",
            "files_fetched": len(kl_ok_urls),
            "first_url": kl_ok_urls[0] if kl_ok_urls else None,
            "last_url": kl_ok_urls[-1] if kl_ok_urls else None,
            "bars": int(len(kl_arr)),
            "start_ts": int(kl_arr[0, 0]) if len(kl_arr) else None,
            "end_ts": int(kl_arr[-1, 0]) if len(kl_arr) else None,
            "start_utc": _utc_iso(int(kl_arr[0, 0])) if len(kl_arr) else None,
            "end_utc": _utc_iso(int(kl_arr[-1, 0])) if len(kl_arr) else None,
        }
        return entry

    def sync_all(
        self,
        symbols: Iterable[str] = MAJORS,
        refresh: bool = False,
        fetch_futures: bool = True,
    ) -> dict[str, dict]:
        """Ensure spot 1h + 6-label regimes + Binance UM Futures caches are ready."""
        out: dict[str, dict] = {}
        for sym in symbols:
            h1, labels = self.load_spot_1h_with_regimes(sym, refresh=refresh)
            start_ts = int(h1["ts"][0])
            end_ts = int(h1["ts"][-1])
            if fetch_futures:
                self.sync_futures_symbol(sym, start_ts=start_ts, end_ts=end_ts, refresh=refresh)
            out[sym] = self.manifest["symbols"][sym]
        self._save_manifest()
        return out

    def load_symbol_bundle(self, sym: str) -> dict:
        """Load cached spot 1h, 6-label regimes, funding, and perp 1h arrays for sym."""
        h1, labels = self.load_spot_1h_with_regimes(sym, refresh=False)
        fr_path = self.cache_dir / f"funding_{sym}.npy"
        pk_path = self.cache_dir / f"perp1h_{sym}.npy"
        fr_arr = np.load(fr_path) if fr_path.exists() else np.empty((0, 3), dtype=np.float64)
        pk_arr = np.load(pk_path) if pk_path.exists() else np.empty((0, 7), dtype=np.float64)
        perp_1h = {
            "ts": pk_arr[:, 0].astype(np.int64) if len(pk_arr) else np.empty(0, dtype=np.int64),
            "o": pk_arr[:, 1] if len(pk_arr) else np.empty(0, dtype=np.float64),
            "h": pk_arr[:, 2] if len(pk_arr) else np.empty(0, dtype=np.float64),
            "l": pk_arr[:, 3] if len(pk_arr) else np.empty(0, dtype=np.float64),
            "c": pk_arr[:, 4] if len(pk_arr) else np.empty(0, dtype=np.float64),
            "v": pk_arr[:, 5] if len(pk_arr) else np.empty(0, dtype=np.float64),
            "qv": pk_arr[:, 6] if len(pk_arr) else np.empty(0, dtype=np.float64),
        }
        funding = {
            "ts": fr_arr[:, 0].astype(np.int64) if len(fr_arr) else np.empty(0, dtype=np.int64),
            "interval_h": fr_arr[:, 1] if len(fr_arr) else np.empty(0, dtype=np.float64),
            "rate": fr_arr[:, 2] if len(fr_arr) else np.empty(0, dtype=np.float64),
        }
        return {
            "symbol": sym,
            "spot_1h": h1,
            "regime_6": labels,
            "funding": funding,
            "perp_1h": perp_1h,
            "meta": self.manifest["symbols"].get(sym, {}),
        }
