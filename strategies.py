from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass
from pathlib import Path

# Immutable safety ceilings; never part of the genome.
MAX_RISK_PER_TRADE = 0.01
MAX_DAILY_LOSS = 0.03
MAX_POSITION_FRACTION = 0.20

# The frozen policy is the EFFECTIVE limit. The constants above are the hard
# code ceilings; the signed policy is stricter and is what the simulator must
# actually enforce. SECURITY F-09: the frozen `max_position_pct` used to be
# validated and then ignored, because the simulator sized at the hardcoded
# 0.20. It is now read from the sealed policy on every call.
import security.policy_constants as _policy


def effective_limits():
    """The limits the simulator must enforce: frozen policy, clamped by ceilings.

    Rebuilt from sealed literals on every call, so rebinding a module global
    cannot widen what the simulator does.
    """
    frozen = _policy.frozen_policy()
    return {
        "max_risk_per_trade": min(
            MAX_RISK_PER_TRADE, float(frozen["max_risk_per_trade_pct"]) / 100.0
        ),
        "max_daily_loss": min(
            MAX_DAILY_LOSS, float(frozen["max_daily_loss_pct"]) / 100.0
        ),
        "max_position_fraction": min(
            MAX_POSITION_FRACTION, float(frozen["max_position_pct"]) / 100.0
        ),
    }


RULES = {
    "signal": {
        "satellite": {
            "wallets": (2, 5),
            "quality": (.55, .95),
            "minutes": (2, 30),
        },
        "bounce": {
            "trend_bars": (12, 40),
            "range_bars": (3, 12),
            "range_width": (.02, .12),
            "breakout": (.07, .12),
        },
        "sitting": {
            "bars": (5, 20),
            "width": (.01, .035),
            "volume_ratio": (1.2, 4),
            "bid_ratio": (1.2, 4),
            "ask_eaten": (.2, .9),
        },
        # Volatility-scaled breakout. Every threshold is expressed in units of
        # REALISED volatility (sigma of log returns over `lookback` bars), so
        # the same genome fires on BTCUSDT 1h and on a 4h altcoin bar without
        # being re-tuned. This is the family that fixes the "never enters the
        # market" defect: `bounce` demanded a fixed 3% trend and 7% breakout,
        # which on BTCUSDT 1h (median 3-bar range 0.91%) is unreachable.
        "vol_break": {
            "lookback": (20, 120),
            "range_bars": (3, 12),
            "trend_bars": (6, 40),
            "trend_sigma": (0.0, 3.0),
            "range_sigma": (1.0, 6.0),
            "break_sigma": (0.25, 3.0),
        },
    },
    "filter": {
        "none": {},
        "trend": {"bars": (10, 50)},
        "quiet": {"max_vol": (.01, .10)},
    },
    "sizing": {
        "fixed": {"fraction": (.02, .20)},
        "volatility": {
            "fraction": (.02, .20),
            "target_vol": (.01, .10),
        },
    },
    "exit": {
        "fixed": {"stop": (.02, .04), "target": (.07, .12)},
        "trailing": {"stop": (.02, .04), "trail": (.02, .10)},
    },
}

SLOTS = tuple(RULES)


class InvalidStrategy(ValueError):
    pass


class RailBreach(InvalidStrategy):
    pass


def required_params(spec):
    return {
        f"{slot}.{key}": bounds
        for slot in SLOTS
        for key, bounds in RULES[slot][spec[slot]].items()
    }


def validate(spec):
    if not isinstance(spec, dict):
        raise InvalidStrategy("Strategy must be a dictionary")

    if set(spec) != set(SLOTS) | {"params"}:
        raise RailBreach("Unknown or forbidden genome fields")

    for slot in SLOTS:
        choice = spec[slot]
        if not isinstance(choice, str) or choice not in RULES[slot]:
            raise InvalidStrategy(f"Unknown {slot}: {choice}")

    if not isinstance(spec["params"], dict):
        raise InvalidStrategy("params must be a dictionary")

    expected = required_params(spec)
    supplied = spec["params"]

    if set(supplied) != set(expected):
        raise InvalidStrategy(
            f"Conditional parameter mismatch: "
            f"{set(supplied) ^ set(expected)}"
        )

    for name, (lo, hi) in expected.items():
        value = supplied[name]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not lo <= value <= hi
        ):
            raise InvalidStrategy(f"Invalid range: {name}={value}")

    return spec


def load_bars(path):
    bars = [
        json.loads(line)
        for line in Path(path).read_text().splitlines()
        if line.strip()
    ]

    for bar in bars:
        for key in (
            "ts", "o", "h", "l", "c", "v",
            "liquidity_sol", "spread_bps",
        ):
            value = bar.get(key)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(f"Missing/invalid market field: {key}")

        if not (
            0 < bar["l"]
            <= min(bar["o"], bar["c"])
            <= max(bar["o"], bar["c"])
            <= bar["h"]
        ):
            raise ValueError("Invalid OHLC candle")

        if min(
            bar["v"],
            bar["liquidity_sol"],
            bar["spread_bps"],
        ) < 0:
            raise ValueError("Negative market field")

    if any(
        a["ts"] >= b["ts"]
        for a, b in zip(bars, bars[1:])
    ):
        raise ValueError("Bars must be strictly chronological")

    return bars


def volatility(history, n=20):
    closes = [bar["c"] for bar in history[-(n + 1):]]
    if len(closes) < n + 1:
        return None

    returns = [
        math.log(b / a)
        for a, b in zip(closes, closes[1:])
    ]
    return statistics.pstdev(returns)


def raw_regime(history):
    if len(history) < 25:
        return "UNKNOWN"

    vol = volatility(history)
    change = history[-1]["c"] / history[-21]["c"] - 1

    if vol > .055:
        return "VOLATILE"
    if change < -.08:
        return "BEAR"
    if change > .08:
        return "BULL"
    return "RANGE"


def regime(history):
    if len(history) < 27:
        return "UNKNOWN"

    recent = [
        raw_regime(history[:i])
        for i in (
            len(history) - 2,
            len(history) - 1,
            len(history),
        )
    ]

    return (
        recent[0]
        if len(set(recent)) == 1
        else "TRANSITION"
    )


def entry_signal(spec, history):
    params = spec["params"]

    if len(history) < 50:
        return False

    if spec["filter"] == "trend":
        n = round(params["filter.bars"])
        average = statistics.mean(
            bar["c"] for bar in history[-n:]
        )
        if history[-1]["c"] <= average:
            return False

    elif spec["filter"] == "quiet":
        vol = volatility(history)
        if vol is None or vol > params["filter.max_vol"]:
            return False

    now = history[-1]
    name = spec["signal"]

    # Satellite Sweep: multiple independently qualified
    # wallets purchasing within a recent observation window.
    if name == "satellite":
        start = now["ts"] - params["signal.minutes"] * 60
        wallets = set()

        for bar in history:
            if bar["ts"] < start:
                continue

            for event in bar.get("wallet_buys", []):
                ts = event.get("ts", -1)
                if (
                    start <= ts <= now["ts"]
                    and event.get(
                        "quality_asof_ts", float("inf")
                    ) <= ts
                    and event.get("quality", 0)
                    >= params["signal.quality"]
                    and event.get("wallet")
                ):
                    wallets.add(event["wallet"])

        return len(wallets) >= math.ceil(
            params["signal.wallets"]
        )

    # Look-Back Bounce-Back: established trend,
    # consolidation, then confirmed breakout.
    if name == "bounce":
        rn = round(params["signal.range_bars"])
        tn = round(params["signal.trend_bars"])

        previous = history[-rn-1:-1]
        trend = history[-rn-tn-1:-rn-1]

        if len(trend) < tn:
            return False

        if trend[-1]["c"] <= trend[0]["c"] * 1.03:
            return False

        high = max(bar["h"] for bar in previous)
        low = min(bar["l"] for bar in previous)

        return (
            high / low - 1 <= params["signal.range_width"]
            and now["c"]
            >= high * (1 + params["signal.breakout"])
        )

    # Volatility-scaled breakout. All thresholds are multiples of realised
    # sigma, so the family is scale-free across symbols and timeframes.
    if name == "vol_break":
        lb = round(params["signal.lookback"])
        rn = round(params["signal.range_bars"])
        tn = round(params["signal.trend_bars"])

        # Sigma is measured on the bars BEFORE the consolidation window, so the
        # threshold is not contaminated by the move it is trying to detect.
        sigma = volatility(history[: len(history) - rn], n=lb)
        if sigma is None or sigma <= 0:
            return False

        previous = history[-rn - 1:-1]
        trend = history[-rn - tn - 1:-rn - 1]
        if len(previous) < rn or len(trend) < tn:
            return False

        # 1. Trend: the move into the consolidation, in sigma units.
        trend_move = math.log(trend[-1]["c"] / trend[0]["c"])
        if trend_move < params["signal.trend_sigma"] * sigma * math.sqrt(tn):
            return False

        # 2. Consolidation: the range must be TIGHT relative to sigma.
        high = max(bar["h"] for bar in previous)
        low = min(bar["l"] for bar in previous)
        if high <= 0 or low <= 0:
            return False
        range_width = math.log(high / low)
        if range_width > params["signal.range_sigma"] * sigma * math.sqrt(rn):
            return False

        # 3. Breakout: close above the consolidation high by a sigma-scaled
        #    margin. This is the entry trigger.
        return now["c"] >= high * math.exp(params["signal.break_sigma"] * sigma)

    # Sitting Is Quitting: narrowing price range,
    # rising volume, favorable order-book pressure.
    n = round(params["signal.bars"])
    previous = history[-n-1:-1]

    high = max(bar["h"] for bar in previous)
    low = min(bar["l"] for bar in previous)
    average_volume = statistics.mean(
        bar["v"] for bar in previous
    )

    return (
        high / low - 1 <= params["signal.width"]
        and average_volume > 0
        and now["v"] >= (
            average_volume * params["signal.volume_ratio"]
        )
        and now.get("bid_ask_ratio", 0)
        >= params["signal.bid_ratio"]
        and now.get("ask_depletion", 0)
        >= params["signal.ask_eaten"]
        and now["c"] > high
    )


@dataclass
class Strategy:
    spec: dict

    def enter(self, history):
        return entry_signal(self.spec, history)

    def size(self, history):
        params = self.spec["params"]
        fraction = params["sizing.fraction"]

        if self.spec["sizing"] == "volatility":
            vol = volatility(history)
            if vol is None or vol <= 0:
                return 0
            fraction *= min(
                1, params["sizing.target_vol"] / vol
            )

        return min(fraction, effective_limits()["max_position_fraction"])


def compile_spec(spec):
    validate(spec)
    return Strategy(spec)


def simulate(
    bars,
    spec,
    start=50,
    end=None,
    initial=.5,
    fee_bps=30,
    slippage_bps=30,
    finalize=True,
):
    """Chronological, paper-only, single-position simulation."""
    strategy = compile_spec(spec)

    end = len(bars) if end is None else min(end, len(bars))

    if (
        start < 50
        or start >= end
        or initial <= 0
        or fee_bps < 0
        or slippage_bps < 0
    ):
        raise ValueError("Invalid simulation arguments")

    cash = initial
    qty = 0.0
    entry_cost = entry_price = peak = 0.0
    entry_ts = 0
    entry_regime = "UNKNOWN"
    pending = False

    equity_peak = initial
    worst_dd = 0.0
    day_start = initial
    last_day = None
    halted = False
    trades = []
    curve = []
    rugs = 0

    buy_cost = fee_bps / 10000
    sell_cost = fee_bps / 10000

    for i in range(start, end):
        bar = bars[i]
        day = int(bar["ts"] // 86400)

        if day != last_day:
            last_day = day
            day_start = cash + qty * bar["o"]
            halted = False

        current_regime = regime(bars[:i+1])

        # Orders are decided using previous data,
        # then paper-filled on the next candle's open.
        # Use previous completed bar's liquidity_sol and spread_bps because
        # the fill bar's full-bar volume is unknown at its open.
        if pending and not qty and not halted:
            prev_bar = bars[i - 1]
            fraction = strategy.size(bars[:i])
            stop = spec["params"]["exit.stop"]

            risk_budget = (
                cash * effective_limits()["max_risk_per_trade"] / stop
            )
            budget = min(
                cash * fraction,
                risk_budget,
                prev_bar["liquidity_sol"] * .005,
            )

            price = bar["o"] * (
                1
                + slippage_bps / 10000
                + prev_bar["spread_bps"] / 20000
            )

            if price > 0 and budget > 0:
                qty = budget / (price * (1 + buy_cost))
                entry_cost = qty * price * (1 + buy_cost)
                cash -= entry_cost

                entry_price = peak = price
                entry_ts = bar["ts"]
                entry_regime = regime(bars[:i])

        pending = False

        if qty:
            params = spec["params"]
            stop_price = entry_price * (
                1 - params["exit.stop"]
            )

            if spec["exit"] == "trailing":
                stop_price = max(
                    stop_price,
                    peak * (1 - params["exit.trail"]),
                )

            target_price = (
                entry_price * (1 + params["exit.target"])
                if spec["exit"] == "fixed"
                else float("inf")
            )

            exit_price = None
            rugged = bool(bar.get("rug", False))

            # Conservative rule: stop takes priority
            # if target and stop occur in the same bar.
            if rugged:
                exit_price = 0.0
                rugs += 1
            elif bar["l"] <= stop_price:
                exit_price = min(bar["o"], stop_price)
            elif bar["h"] >= target_price:
                exit_price = target_price
            elif finalize and i == end - 1:
                exit_price = bar["c"]

            if exit_price is not None:
                proceeds_price = max(
                    0,
                    exit_price * (
                        1
                        - slippage_bps / 10000
                        - bar["spread_bps"] / 20000
                    ),
                )
                proceeds = (
                    qty * proceeds_price * (1 - sell_cost)
                )
                pnl = proceeds - entry_cost
                cash += proceeds

                trades.append({
                    "entry_ts": entry_ts,
                    "exit_ts": bar["ts"],
                    "regime": entry_regime,
                    "pnl_sol": pnl,
                    "net_return": pnl / entry_cost,
                    "rug": rugged,
                })
                qty = 0.0
            else:
                peak = max(peak, bar["c"])

        equity = cash + qty * bar["c"]

        # Independent daily-loss kill switch.
        if equity <= day_start * (1 - effective_limits()["max_daily_loss"]):
            halted = True

            if qty:
                proceeds = max(
                    0,
                    qty * bar["c"] * (
                        1
                        - sell_cost
                        - slippage_bps / 10000
                        - bar["spread_bps"] / 20000
                    ),
                )
                cash += proceeds
                pnl = proceeds - entry_cost

                trades.append({
                    "entry_ts": entry_ts,
                    "exit_ts": bar["ts"],
                    "regime": entry_regime,
                    "pnl_sol": pnl,
                    "net_return": pnl / entry_cost,
                    "rug": False,
                })
                qty = 0.0
                equity = cash

        equity_peak = max(equity_peak, equity)
        worst_dd = max(
            worst_dd, 1 - equity / equity_peak
        )
        curve.append(equity)

        if not qty and not halted and i + 1 < end:
            if current_regime not in (
                "UNKNOWN", "TRANSITION"
            ):
                pending = strategy.enter(bars[:i+1])

    return {
        "trades": trades,
        "trade_count": len(trades),
        "net_return": curve[-1] / initial - 1,
        "max_drawdown": worst_dd,
        "win_rate": (
            sum(t["pnl_sol"] > 0 for t in trades)
            / len(trades)
            if trades else 0
        ),
        "rug_exposure": rugs,
        "ending_equity": curve[-1],
        "equity_curve": curve,
    }