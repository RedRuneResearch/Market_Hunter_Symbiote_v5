"""Self-backtesting: the engine measures a candidate before it surfaces it.

Nothing is proposed without a measurement behind it. This package runs the
desk's walk-forward and holdout discipline over a candidate and returns the
evidence the fitness function consumes.

It does NOT contain a private simulator. The default evaluator is the supplied
`bt.runner.evaluate`; a real BACKTEST evaluator can be injected instead, and the
packet shape does not change. The engine consumes BACKTEST's output; it never
writes its own simulator to get a better number.
"""
