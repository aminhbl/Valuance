"""Reconciliation: adjusted comps -> value range, confidence, and flags.

This module also owns the fallback ladder: it walks the search tiers from
strict to wide, stops at the first tier that yields enough comps, and
escalates to "manual review" when even the widest tier can't. Every
relaxation is recorded as a flag and penalizes confidence.
"""

from __future__ import annotations

import math
from datetime import date
from statistics import median

from comp_agent import config
from comp_agent.data.repository import SalesRepository
from comp_agent.engine.adjustments import adjust_comp
from comp_agent.engine.market import estimate_trend
from comp_agent.engine.scoring import search_comps
from comp_agent.schemas import (
    AdjustedComp,
    Confidence,
    Flag,
    FlagSeverity,
    MarketTrend,
    SubjectProperty,
    ValuationResult,
)


def trim_outliers(comps: list[AdjustedComp]) -> tuple[list[AdjustedComp], int]:
    """Drop comps whose adjusted price is a modified-z outlier (MAD-based)."""
    if len(comps) < config.OUTLIER_MIN_SAMPLE:
        return comps, 0
    prices = [c.adjusted_price for c in comps]
    med = median(prices)
    mad = median(abs(p - med) for p in prices)
    if mad == 0:
        return comps, 0
    kept = [
        c for c in comps
        if abs(0.6745 * (c.adjusted_price - med) / mad) <= config.OUTLIER_MAD_THRESHOLD
    ]
    # Never trim below the minimum viable comp count.
    if len(kept) < config.MIN_COMPS:
        return comps, 0
    return kept, len(comps) - len(kept)


def _reconcile(comps: list[AdjustedComp]) -> tuple[int, int, int, float]:
    """Similarity-weighted mean and a spread-based range.

    Returns (point, low, high, spread_cv).
    """
    weights = [c.comp.similarity for c in comps]
    prices = [c.adjusted_price for c in comps]
    total_w = sum(weights) or 1.0
    point = sum(w * p for w, p in zip(weights, prices)) / total_w
    var = sum(w * (p - point) ** 2 for w, p in zip(weights, prices)) / total_w
    std = math.sqrt(var)
    half = max(std, config.MIN_RANGE_HALF_WIDTH_PCT * point)
    mean_p = sum(prices) / len(prices)
    cv = (math.sqrt(sum((p - mean_p) ** 2 for p in prices) / len(prices)) / mean_p) if mean_p else 0.0
    return int(round(point)), int(round(point - half)), int(round(point + half)), cv


def _grade_confidence(
    n: int, mean_similarity: float, spread_cv: float, mean_gross: float, tier_index: int
) -> Confidence:
    if n < config.MIN_COMPS:
        return Confidence.INSUFFICIENT
    if (
        n >= config.HIGH_MIN_COMPS
        and mean_similarity >= config.HIGH_MIN_SIMILARITY
        and spread_cv <= config.HIGH_MAX_SPREAD_CV
        and mean_gross <= config.HIGH_MAX_GROSS_ADJ
        and tier_index == 0
    ):
        return Confidence.HIGH
    if (
        n <= config.LOW_MAX_COMPS
        or spread_cv > config.LOW_SPREAD_CV
        or mean_gross > config.LOW_GROSS_ADJ
        or tier_index >= len(config.SEARCH_LADDER) - 1
    ):
        return Confidence.LOW
    return Confidence.MEDIUM


def value_at_tier(
    subject: SubjectProperty,
    repo: SalesRepository,
    tier_index: int,
    trend: MarketTrend,
    as_of: date | None = None,
) -> ValuationResult:
    """Run the full pipeline at one specific tier (no ladder walking)."""
    tier = config.SEARCH_LADDER[tier_index]
    candidates = repo.candidates(subject.city, subject.property_type)
    scored = search_comps(subject, candidates, tier, as_of=as_of)
    adjusted = [adjust_comp(subject, c, trend) for c in scored]
    adjusted, n_trimmed = trim_outliers(adjusted)

    flags: list[Flag] = []
    if tier_index > 0:
        months = tier.max_age_days // 30
        flags.append(Flag(
            code="search_widened",
            severity=FlagSeverity.WARNING,
            message=(
                f"Too few comparables met the strict criteria, so the search was "
                f"widened to tier {tier_index + 1} of 3 ({tier.radius_km:g} km, "
                f"{months} months, ±{tier.sqft_band:.0%} size). Wider searches "
                "admit weaker comparables, so confidence is capped below HIGH."
            ),
        ))
    if n_trimmed:
        flags.append(Flag(
            code="outliers_removed",
            severity=FlagSeverity.INFO,
            message=(
                f"{n_trimmed} comparable(s) were excluded because their adjusted "
                "prices sat far outside the rest of the set — usually an atypical "
                "sale (major renovation, distress, or a data error) that would "
                "distort the estimate."
            ),
        ))
    if trend and not trend.reliable:
        flags.append(Flag(
            code="market_trend_unreliable",
            severity=FlagSeverity.WARNING,
            message=(
                f"Only {trend.n_sales} sales were available to estimate the "
                f"{trend.city} market trend — too few for a reliable fit, so comp "
                "prices were NOT adjusted for market movement. Older comps may "
                "under- or over-state today's value."
            ),
        ))
    for c in adjusted:
        flags.extend(
            Flag(code=f.code, severity=f.severity,
                 message=f"Comp {c.comp.sale.id}: {f.message}")
            for f in c.flags
        )

    if len(adjusted) < config.MIN_COMPS:
        flags.append(Flag(
            code="manual_review_required",
            severity=FlagSeverity.CRITICAL,
            message=(
                f"Only {len(adjusted)} comparable(s) were found even at the widest "
                f"search tier — below the minimum of {config.MIN_COMPS}. The engine "
                "does not issue a value on this little evidence; order a full "
                "third-party appraisal."
            ),
        ))
        return ValuationResult(
            point_estimate=None, range_low=None, range_high=None,
            confidence=Confidence.INSUFFICIENT, comps=adjusted,
            tier_used=tier_index + 1, flags=flags, market_trend=trend,
        )

    point, low, high, cv = _reconcile(adjusted)
    mean_sim = sum(c.comp.similarity for c in adjusted) / len(adjusted)
    mean_gross = sum(c.gross_adjustment_ratio for c in adjusted) / len(adjusted)
    confidence = _grade_confidence(len(adjusted), mean_sim, cv, mean_gross, tier_index)

    return ValuationResult(
        point_estimate=point, range_low=low, range_high=high,
        confidence=confidence, comps=adjusted,
        tier_used=tier_index + 1, flags=flags, market_trend=trend,
    )


def run_valuation(
    subject: SubjectProperty, repo: SalesRepository, as_of: date | None = None
) -> ValuationResult:
    """Walk the ladder: first tier that yields MIN_COMPS wins."""
    trend = estimate_trend(subject.city, repo.city_sales(subject.city))
    result: ValuationResult | None = None
    for tier_index in range(len(config.SEARCH_LADDER)):
        result = value_at_tier(subject, repo, tier_index, trend, as_of=as_of)
        if len(result.comps) >= config.MIN_COMPS:
            return result
    assert result is not None
    return result  # widest tier, INSUFFICIENT -> manual review
