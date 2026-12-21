"""Symbiote v5 Market Hunter package (offline mispricing discovery)."""
from hunter.data_feeds import DataFeedManager, MAJORS, PERP_MAP
from hunter.regime_6label import LABELS, LCFG, label_6_causal, resample_ohlcv
from hunter.scanner import (
    HLZ_CANONICAL_T,
    IS_OOS_CUT,
    CandidateSpec,
    MarketHunter,
    TradeEvent,
    TrialResult,
    summarize_returns,
)

__all__ = [
    "CandidateSpec",
    "DataFeedManager",
    "HLZ_CANONICAL_T",
    "IS_OOS_CUT",
    "LABELS",
    "LCFG",
    "MAJORS",
    "MarketHunter",
    "PERP_MAP",
    "TradeEvent",
    "TrialResult",
    "label_6_causal",
    "resample_ohlcv",
    "summarize_returns",
]
