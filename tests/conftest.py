"""Hand-built fixtures: a known subject with comps whose correct treatment
is obvious by construction, so assertions test behaviour rather than echo
the implementation."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from comp_agent.data.repository import JsonSalesRepository
from comp_agent.schemas import MarketTrend, PropertyType, SaleRecord, SubjectProperty

TODAY = date(2026, 6, 1)
SUBJECT_LAT, SUBJECT_LON = 51.031, -114.125


@pytest.fixture
def subject() -> SubjectProperty:
    return SubjectProperty(
        address="128 Aspen Dr SW",
        city="Calgary",
        neighbourhood="Killarney",
        latitude=SUBJECT_LAT,
        longitude=SUBJECT_LON,
        property_type=PropertyType.DETACHED,
        beds=4,
        baths=2.5,
        sqft=1850,
        year_built=2012,
        garage_spaces=2,
        basement_finished=True,
    )


def make_sale(
    id: str = "S1",
    *,
    price: int = 800_000,
    days_ago: int = 30,
    lat_offset: float = 0.003,  # ~0.33 km north
    lon_offset: float = 0.0,
    sqft: int = 1850,
    beds: int = 4,
    baths: float = 2.5,
    year_built: int = 2012,
    garage: int = 2,
    basement: bool = True,
    ptype: PropertyType = PropertyType.DETACHED,
    city: str = "Calgary",
    neighbourhood: str = "Killarney",
) -> SaleRecord:
    return SaleRecord(
        id=id,
        address=f"{id} Test St",
        city=city,
        neighbourhood=neighbourhood,
        latitude=SUBJECT_LAT + lat_offset,
        longitude=SUBJECT_LON + lon_offset,
        property_type=ptype,
        beds=beds,
        baths=baths,
        sqft=sqft,
        year_built=year_built,
        garage_spaces=garage,
        basement_finished=basement,
        sale_price=price,
        sale_date=TODAY - timedelta(days=days_ago),
    )


@pytest.fixture
def flat_trend() -> MarketTrend:
    """Reliable trend with zero appreciation: isolates feature adjustments."""
    return MarketTrend(
        city="Calgary", annual_pct=0.0, median_ppsf=420.0, n_sales=100, reliable=True
    )


def repo_of(records: list[SaleRecord]) -> JsonSalesRepository:
    return JsonSalesRepository(records)
