"""Proposal output: concrete candidates and adjustments, addressed to HEAD OF DESK.

Every proposal carries the evidence that justifies it. The engine prepares the
packet; a human signs. The engine never promotes itself.

A proposal is one of:
  * `NEW_STRATEGY`      — a candidate genome that survived the veto set and
                          ranked well on the composite.
  * `PARAMETER_ADJUST`  — a concrete change to an existing desk strategy, with
                          the measured before/after.
  * `RETIRE`            — a strategy whose live outcomes diverged from its
                          backtest, or which is losing in a regime.

Every proposal includes the tests it ran and their results: what was tested, on
what data, with what settings, what passed, what failed, and what it therefore
recommends.
"""
