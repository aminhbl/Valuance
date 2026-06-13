"""City-level market trend, estimated from the sales data itself.

A least-squares fit of $/sqft against sale date gives an annualized
appreciation rate used to time-adjust older comps. Deriving the trend from
the same dataset the comps come from keeps the adjustment internally
consistent — no external index to drift out of sync.
"""

from __future__ import annotations

from datetime import date
from statistics import median

from comp_agent import config
from comp_agent.schemas import MarketTrend, SaleRecord


def estimate_trend(city: str, sales: list[SaleRecord]) -> MarketTrend:
    if not sales:
        return MarketTrend(city=city, annual_pct=0.0, median_ppsf=0.0, n_sales=0, reliable=False)

    ppsf = [s.sale_price / s.sqft for s in sales]
    med_ppsf = median(ppsf)

    if len(sales) < config.TREND_MIN_SALES:
        return MarketTrend(
            city=city, annual_pct=0.0, median_ppsf=med_ppsf,
            n_sales=len(sales), reliable=False,
        )

    origin = min(s.sale_date for s in sales)
    xs = [(s.sale_date - origin).days for s in sales]
    ys = ppsf
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return MarketTrend(
            city=city, annual_pct=0.0, median_ppsf=med_ppsf,
            n_sales=n, reliable=False,
        )
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / sxx
    annual_pct = slope * 365.0 / mean_y

    return MarketTrend(
        city=city, annual_pct=annual_pct, median_ppsf=med_ppsf,
        n_sales=n, reliable=True,
    )


def time_adjustment(sale_price: int, age_days: int, trend: MarketTrend) -> int:
    """CAD to add to a comp's sale price to bring it to today's market."""
    if not trend.reliable or age_days <= 0:
        return 0
    factor = (1 + trend.annual_pct) ** (age_days / 365.0)
    return int(round(sale_price * (factor - 1)))


def age_in_days(sale_date: date, as_of: date | None = None) -> int:
    return ((as_of or date.today()) - sale_date).days
