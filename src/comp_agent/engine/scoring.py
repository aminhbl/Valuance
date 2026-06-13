"""Comp selection: hard filters per search tier, then weighted similarity.

Hard filters mirror what an underwriter would refuse to look past (wrong
property type, too far, too stale, wrong size class). Everything softer is a
graded component score blended with the weights in config — so a near-miss
on one attribute costs score instead of discarding the comp.
"""

from __future__ import annotations

import math
from datetime import date

from comp_agent import config
from comp_agent.engine.market import age_in_days
from comp_agent.schemas import SaleRecord, ScoredComp, SearchTier, SubjectProperty


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _step_score(diff: float, full: float = 0.0, half: float = 1.0) -> float:
    if diff <= full:
        return 1.0
    if diff <= half:
        return 0.5
    return 0.0


def _component_scores(
    subject: SubjectProperty, sale: SaleRecord,
    distance_km: float, age_days: int, tier: SearchTier,
) -> dict[str, float]:
    return {
        "distance": max(0.0, 1.0 - distance_km / tier.radius_km),
        "recency": max(0.0, 1.0 - age_days / tier.max_age_days),
        "sqft": max(0.0, 1.0 - abs(sale.sqft - subject.sqft) / (0.3 * subject.sqft)),
        "beds": _step_score(abs(sale.beds - subject.beds)),
        "baths": _step_score(abs(sale.baths - subject.baths), full=0.0, half=1.0),
        "year_built": max(0.0, 1.0 - abs(sale.year_built - subject.year_built) / 40.0),
        "garage": _step_score(abs(sale.garage_spaces - subject.garage_spaces)),
        "basement": 1.0 if sale.basement_finished == subject.basement_finished else 0.0,
        "neighbourhood": 1.0 if sale.neighbourhood == subject.neighbourhood else 0.0,
    }


def search_comps(
    subject: SubjectProperty,
    candidates: list[SaleRecord],
    tier: SearchTier,
    as_of: date | None = None,
) -> list[ScoredComp]:
    """Filter `candidates` against `tier`, score survivors, return the best."""
    scored: list[ScoredComp] = []
    for sale in candidates:
        if sale.city.lower() != subject.city.lower():
            continue
        if sale.property_type != subject.property_type:
            continue
        if abs(sale.sqft - subject.sqft) > tier.sqft_band * subject.sqft:
            continue
        age = age_in_days(sale.sale_date, as_of)
        if age < 0 or age > tier.max_age_days:
            continue
        dist = haversine_km(subject.latitude, subject.longitude, sale.latitude, sale.longitude)
        if dist > tier.radius_km:
            continue

        components = _component_scores(subject, sale, dist, age, tier)
        similarity = sum(config.SIMILARITY_WEIGHTS[k] * v for k, v in components.items())
        scored.append(ScoredComp(
            sale=sale, distance_km=round(dist, 2), age_days=age,
            similarity=round(similarity, 4), components=components,
        ))

    scored.sort(key=lambda c: c.similarity, reverse=True)
    return scored[: config.TARGET_COMPS]
