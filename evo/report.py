"""Per-generation reports with a lineage table.

Every generation writes `reports/gen-<n>.md`: the population, the veto rate, the
veto reasons, the survivors, and a lineage table naming each genome's parents
and operators. The report is the audit trail; it is written from the registry
and the lineage file, never from memory.
"""
from __future__ import annotations

from pathlib import Path


def _fmt(x, places=4):
    if x is None:
        return "—"
    if isinstance(x, float):
        return ("%%.%df" % places) % x
    return str(x)


def render_generation(report, lineage_table, *, learning_summary=None,
                      proposals=None, title="Genetic Algo"):
    """Render one generation report as Markdown."""
    lines = []
    lines.append("# %s — generation %d" % (title, report["generation"]))
    lines.append("")
    lines.append("**Status:** offline research run · paper and shadow only · "
                 "no signing, no order routing, no promotion.")
    lines.append("")
    lines.append("## Headline")
    lines.append("")
    lines.append("| metric | value |")
    lines.append("|---|---|")
    lines.append("| generation | %d |" % report["generation"])
    lines.append("| population size | %d |" % report["population_size"])
    lines.append("| survivors | %d |" % report["survivors"])
    lines.append("| vetoed | %d |" % report["vetoed"])
    lines.append("| **veto rate** | **%s** |" % _fmt(report["veto_rate"]))
    lines.append("| elitism | %d carried forward |" % report["elite"])
    lines.append("| seed | %d |" % report["seed"])
    lines.append("| cost floor | fee %s bps / slippage %s bps |"
                 % (_fmt(report["fee_bps"], 1), _fmt(report["slippage_bps"], 1)))
    lines.append("| elapsed | %s s |" % _fmt(report["elapsed_seconds"], 3))
    lines.append("")
    lines.append("**Best three genome IDs:** %s"
                 % (", ".join("`%s`" % g for g in report["best_three"]) or "—"))
    lines.append("")
    lines.append("**Lineage file:** `%s`" % report["lineage_path"])
    lines.append("")
    lines.append("**Registry:** `%s`" % report["registry_path"])
    lines.append("")

    lines.append("## Veto reasons")
    lines.append("")
    if report["veto_reasons"]:
        lines.append("| veto | genomes failed |")
        lines.append("|---|---|")
        for name, count in report["veto_reasons"].items():
            lines.append("| `%s` | %d |" % (name, count))
    else:
        lines.append("No vetoes fired this generation.")
    lines.append("")
    lines.append("> A run where most children are vetoed is a run searching in the "
                 "wrong space, not a run that is working well. The veto rate is "
                 "reported every generation for exactly that reason.")
    lines.append("")

    lines.append("## Lineage table")
    lines.append("")
    lines.append("| genome_id | gen | parents | operators | status | score | failed vetoes |")
    lines.append("|---|---|---|---|---|---|---|")
    for row in lineage_table:
        parents = ", ".join("`%s`" % p for p in row["parents"]) or "—"
        lines.append(
            "| `%s` | %d | %s | %s | %s | %s | %s |"
            % (
                row["genome_id"],
                row["generation"],
                parents,
                row["operators"],
                row["status"],
                _fmt(row["score"]),
                row["failed_vetoes"] or "—",
            )
        )
    lines.append("")

    if learning_summary:
        lines.append("## What the engine learned this generation")
        lines.append("")
        for key, value in learning_summary.items():
            lines.append("- **%s:** %s" % (key, value))
        lines.append("")

    if proposals:
        lines.append("## Proposals raised")
        lines.append("")
        for p in proposals:
            lines.append("- `%s` — %s" % (p.get("proposal_id"), p.get("headline")))
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("_Nothing here is deployed, funded or trading. No key, seed phrase "
                 "or signing credential exists in this package. The evolution layer "
                 "writes to exactly one table, the genome registry, and cannot change "
                 "a risk limit, sign a transaction, move funds, or promote itself._")
    lines.append("")
    return "\n".join(lines)


def write_generation(reports_dir, report, lineage_table, **kwargs):
    """Write `reports/gen-<n>.md` and return the path."""
    out = Path(reports_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / ("gen-%d.md" % report["generation"])
    path.write_text(render_generation(report, lineage_table, **kwargs), encoding="utf-8")
    return path
