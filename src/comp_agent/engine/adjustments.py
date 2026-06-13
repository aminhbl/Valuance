"""Dollar adjustments: restate each comp's sale price as if it were the subject.

Sign convention: positive amounts are added to the comp's price because the
subject is superior on that feature (and vice versa). Every adjustment
carries a one-line rationale so it can be shown verbatim to a credit
committee.
"""

from __future__ import annotations

from comp_agent import config
from comp_agent.engine.market import time_adjustment
from comp_agent.schemas import (
    Adjustment,
    AdjustedComp,
    Flag,
    FlagSeverity,
    MarketTrend,
    ScoredComp,
    SubjectProperty,
)


def adjust_comp(
    subject: SubjectProperty, comp: ScoredComp, trend: MarketTrend
) -> AdjustedComp:
    sale = comp.sale
    adjustments: list[Adjustment] = []

    time_amt = time_adjustment(sale.sale_price, comp.age_days, trend)
    if time_amt:
        adjustments.append(Adjustment(
            feature="market_time",
            amount=time_amt,
            rationale=(
                f"Sold {comp.age_days} days ago; {trend.city} trending "
                f"{trend.annual_pct:+.1%}/yr"
            ),
        ))

    marginal_ppsf = trend.median_ppsf * config.MARGINAL_PPSF_FRACTION
    sqft_diff = subject.sqft - sale.sqft
    if sqft_diff and marginal_ppsf:
        adjustments.append(Adjustment(
            feature="size",
            amount=int(round(sqft_diff * marginal_ppsf)),
            rationale=(
                f"{sqft_diff:+d} sqft at marginal ${marginal_ppsf:,.0f}/sqft "
                f"({config.MARGINAL_PPSF_FRACTION:.0%} of median $/sqft)"
            ),
        ))

    bed_diff = subject.beds - sale.beds
    if bed_diff:
        adjustments.append(Adjustment(
            feature="bedrooms", amount=bed_diff * config.BEDROOM_VALUE,
            rationale=f"{bed_diff:+d} bedroom(s) at ${config.BEDROOM_VALUE:,}",
        ))

    bath_diff = subject.baths - sale.baths
    if bath_diff:
        adjustments.append(Adjustment(
            feature="bathrooms", amount=int(round(bath_diff * config.BATHROOM_VALUE)),
            rationale=f"{bath_diff:+.1f} bathroom(s) at ${config.BATHROOM_VALUE:,}",
        ))

    garage_diff = subject.garage_spaces - sale.garage_spaces
    if garage_diff:
        adjustments.append(Adjustment(
            feature="garage", amount=garage_diff * config.GARAGE_SPACE_VALUE,
            rationale=f"{garage_diff:+d} garage space(s) at ${config.GARAGE_SPACE_VALUE:,}",
        ))

    if subject.basement_finished != sale.basement_finished:
        sign = 1 if subject.basement_finished else -1
        adjustments.append(Adjustment(
            feature="basement", amount=sign * config.FINISHED_BASEMENT_VALUE,
            rationale=f"Finished basement valued at ${config.FINISHED_BASEMENT_VALUE:,}",
        ))

    year_diff = subject.year_built - sale.year_built
    if year_diff:
        raw = year_diff * config.AGE_VALUE_PER_YEAR
        capped = max(-config.AGE_ADJUSTMENT_CAP, min(config.AGE_ADJUSTMENT_CAP, raw))
        adjustments.append(Adjustment(
            feature="year_built", amount=capped,
            rationale=(
                f"{year_diff:+d} years newer/older at ${config.AGE_VALUE_PER_YEAR:,}/yr"
                f" (capped at ${config.AGE_ADJUSTMENT_CAP:,})"
            ),
        ))

    adjusted_price = sale.sale_price + sum(a.amount for a in adjustments)
    gross = sum(abs(a.amount) for a in adjustments) / sale.sale_price

    flags: list[Flag] = []
    if gross > config.MAX_GROSS_ADJUSTMENT_RATIO:
        flags.append(Flag(
            code="high_adjustment",
            severity=FlagSeverity.WARNING,
            message=(
                f"Adjustments total {gross:.0%} of this comp's sale price — above "
                f"the {config.MAX_GROSS_ADJUSTMENT_RATIO:.0%} appraisal guideline. "
                "The comp differs substantially from the subject, so it is weak "
                "support for the value."
            ),
        ))

    return AdjustedComp(
        comp=comp,
        adjustments=adjustments,
        adjusted_price=adjusted_price,
        gross_adjustment_ratio=round(gross, 4),
        flags=flags,
    )
