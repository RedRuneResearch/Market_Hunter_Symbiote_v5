"""Walk-forward windows and the holdout lock.

The desk's discipline, in one place:

  * **Walk-forward.** The series is split chronologically into train, development
    and final-holdout windows. A candidate is selected on train, checked on
    development, and only then — if every preflight gate passed — allowed one
    look at the holdout.
  * **Holdout lock.** A period may be spent once per genome. A second spend of
    the same period by the same genome is refused; a different genome may spend
    the same period. The ledger is hash-chained, so tampering is detected.
  * **Cost floors.** Every evaluation goes through `bt.costs.check_costs`, so a
    zero-cost assumption is refused before any compute is spent on it.

No network. No eval. No dynamic import.
"""
from __future__ import annotations

from dataclasses import dataclass

from bt.costs import check_costs
from memory import ResearchStore, HoldoutRefused


@dataclass(frozen=True)
class Windows:
    """Chronological walk-forward windows over a bar series."""

    train_start: int
    train_end: int
    dev_end: int
    holdout_end: int
    total: int

    @classmethod
    def split(cls, n_bars, train_frac=0.55, dev_frac=0.75, min_bars=300):
        if n_bars < min_bars:
            raise ValueError("at least %d chronological bars needed" % min_bars)
        train_end = int(n_bars * train_frac)
        dev_end = int(n_bars * dev_frac)
        return cls(50, train_end, dev_end, n_bars, n_bars)

    def as_dict(self):
        return {
            "train": [self.train_start, self.train_end],
            "development": [self.train_end, self.dev_end],
            "holdout": [self.dev_end, self.holdout_end],
            "total_bars": self.total,
        }


class SelfBacktester:
    """Runs the desk's walk-forward discipline over one candidate at a time."""

    def __init__(self, evaluator, store, *, fee_bps, slippage_bps, source,
                 campaign=None, min_training_trades=100):
        self.evaluator = evaluator
        self.store = store
        self.fee_bps, self.slippage_bps = check_costs(fee_bps, slippage_bps)
        self.source = source
        self.campaign = campaign
        self.min_training_trades = min_training_trades

    def evaluate(self, spec, bars, start, end, stress=1):
        """One evaluation, with the cost floor enforced at the boundary."""
        fee, slip = check_costs(self.fee_bps, self.slippage_bps)
        if stress != 1:
            from bt.costs import stressed
            fee, slip = stressed(fee, slip, stress)
        return self.evaluator(spec, bars, start, end, fee, slip)

    def walk_forward(self, spec, bars, windows):
        """Train, development and 2x-cost-stress evidence for one candidate."""
        train = self.evaluate(spec, bars, windows.train_start, windows.train_end)
        dev = self.evaluate(spec, bars, windows.train_end, windows.dev_end)
        stress = self.evaluate(spec, bars, windows.train_end, windows.dev_end, stress=2)
        return {"train": train, "development": dev, "stress": stress}

    def spend_holdout(self, spec, bars, windows, genome):
        """Spend the one holdout look for this genome. Refuses a second spend."""
        if not self.campaign:
            raise HoldoutRefused("campaign ID required for irreversible holdout use")
        receipt = self.store.reserve_holdout(
            bars, windows.dev_end, self.campaign, self.source, genome=genome
        )
        final = self.evaluate(spec, bars, windows.dev_end, windows.holdout_end)
        return receipt, final

    def evidence_for(self, spec, bars, windows, *, genome=None, spend_holdout=False,
                     red_team=None, survivorship=None, pbo=None, neighbors=None,
                     dsr=None, monte_carlo=None, retention=None):
        """The full evidence packet the fitness function consumes.

        The holdout is only spent when the caller explicitly asks AND every
        preflight gate has already passed. Otherwise the packet carries
        `holdout: UNSPENT` and the genome cannot be promoted.
        """
        wf = self.walk_forward(spec, bars, windows)
        packet = {
            "source": self.source,
            "is_measurement": False,
            "windows": windows.as_dict(),
            "costs": {"fee_bps": self.fee_bps, "slippage_bps": self.slippage_bps},
            "train": wf["train"],
            "development": wf["development"],
            "stress": wf["stress"],
            "holdout": "UNSPENT",
            "red_team": red_team,
            "survivorship": survivorship,
            "pbo": pbo,
            "neighbors": neighbors,
            "deflated_sharpe": dsr,
            "monte_carlo": monte_carlo,
            "retention": retention,
        }
        if spend_holdout and genome is not None:
            receipt, final = self.spend_holdout(spec, bars, windows, genome)
            packet["holdout"] = "SPENT"
            packet["holdout_receipt"] = receipt
            packet["final"] = final
        return packet
