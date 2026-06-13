"""Underwriter report rendering.

The tables and numbers come straight from the engine's `ValuationResult`;
the agent narrative (when present) is inserted between them. In --no-llm
mode the report is identical minus the narrative.
"""

from __future__ import annotations

from datetime import date

from comp_agent.schemas import Confidence, SubjectProperty, ValuationResult

_CONFIDENCE_LABEL = {
    Confidence.HIGH: "HIGH",
    Confidence.MEDIUM: "MEDIUM",
    Confidence.LOW: "LOW",
    Confidence.INSUFFICIENT: "INSUFFICIENT — MANUAL REVIEW REQUIRED",
}


def _money(v: int | None) -> str:
    return f"${v:,}" if v is not None else "—"


def build_report(
    subject: SubjectProperty,
    result: ValuationResult,
    narrative: str | None = None,
) -> str:
    lines: list[str] = []
    lines.append(f"# Comp Analysis — {subject.address}, {subject.city}")
    lines.append(f"*Generated {date.today().isoformat()} · Valuance comp-agent*")
    lines.append("")

    lines.append("## Subject Property")
    lines.append("| Field | Value |")
    lines.append("|---|---|")
    lines.append(f"| Type | {subject.property_type.value} |")
    lines.append(f"| Neighbourhood | {subject.neighbourhood} |")
    lines.append(f"| Size | {subject.sqft:,} sqft · {subject.beds} bed / {subject.baths} bath |")
    lines.append(f"| Year built | {subject.year_built} |")
    lines.append(
        f"| Garage / basement | {subject.garage_spaces} space(s) / "
        f"{'finished' if subject.basement_finished else 'unfinished'} |"
    )
    lines.append("")

    lines.append("## Valuation Summary")
    lines.append("| | |")
    lines.append("|---|---|")
    lines.append(f"| **Estimated value** | **{_money(result.point_estimate)}** |")
    lines.append(f"| Range | {_money(result.range_low)} – {_money(result.range_high)} |")
    lines.append(f"| Confidence | {_CONFIDENCE_LABEL[result.confidence]} |")
    lines.append(f"| Search tier used | {result.tier_used} of 3 |")
    lines.append(f"| Comps used | {len(result.comps)} |")
    if result.market_trend and result.market_trend.reliable:
        lines.append(
            f"| Market trend ({result.market_trend.city}) | "
            f"{result.market_trend.annual_pct:+.1%}/yr · "
            f"median ${result.market_trend.median_ppsf:,.0f}/sqft |"
        )
    lines.append("")

    if result.flags:
        lines.append("## Flags")
        icons = {"info": "ℹ️", "warning": "⚠️", "critical": "⛔"}
        for f in result.flags:
            lines.append(f"- {icons[f.severity.value]} **{f.code}** — {f.message}")
        lines.append("")

    if narrative:
        lines.append("---")
        lines.append(narrative)
        lines.append("")
        lines.append("---")

    lines.append("## Comparable Sales")
    if not result.comps:
        lines.append("*No comparable sales met the search criteria.*")
    for i, c in enumerate(result.comps, 1):
        s = c.comp.sale
        lines.append("")
        lines.append(
            f"### Comp {i}: {s.address}, {s.neighbourhood} "
            f"(similarity {c.comp.similarity:.2f})"
        )
        lines.append(
            f"Sold **{_money(s.sale_price)}** on {s.sale_date.isoformat()} · "
            f"{s.sqft:,} sqft · {s.beds} bed / {s.baths} bath · "
            f"built {s.year_built} · {c.comp.distance_km} km away"
        )
        lines.append("")
        lines.append("| Adjustment | Amount | Rationale |")
        lines.append("|---|---:|---|")
        for a in c.adjustments:
            lines.append(f"| {a.feature} | {a.amount:+,} | {a.rationale} |")
        lines.append(
            f"| **Adjusted price** | **{_money(c.adjusted_price)}** | "
            f"gross adjustment {c.gross_adjustment_ratio:.0%} |"
        )

    lines.append("")
    lines.append("## Methodology")
    lines.append(
        "Comps are selected by hard filters (same city and property type, "
        "distance/recency/size limits per search tier) and ranked by a weighted "
        "similarity score. Each comp's sale price is adjusted feature-by-feature "
        "to restate it as the subject, time-adjusted using a market trend fitted "
        "from the sales data. The estimate is the similarity-weighted mean of "
        "adjusted prices; the range reflects their spread. All dollar values and "
        "thresholds are configured in `comp_agent/config.py`."
    )
    return "\n".join(lines)
