"""Live learning inputs: watch the desk's actual trades and learn from them.

The engine does not trade. It watches the desk's trades, logs them, attributes
their outcomes, and feeds the results into the next generation of candidates.

The journal is append-only JSONL. Ingestion is idempotent: a trade already seen
is not counted twice. Attribution is explicit — every outcome is attributed to
the strategy version, the regime, and the cost assumption that produced it, so
a loss can be traced to a cause rather than averaged into a number.
"""
