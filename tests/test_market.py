from datetime import date

from comp_agent.data.generator import ANNUAL_APPRECIATION, generate
from comp_agent.data.repository import JsonSalesRepository
from comp_agent.engine.market import estimate_trend
from comp_agent.schemas import SaleRecord


def _repo(seed=7, n=2000):
    records = [SaleRecord.model_validate(r) for r in generate(n=n, seed=seed, end_date=date(2026, 6, 1))]
    return JsonSalesRepository(records)


def test_trend_recovers_generator_ground_truth():
    repo = _repo()
    for city in ("Calgary", "Edmonton"):
        trend = estimate_trend(city, repo.city_sales(city))
        truth = ANNUAL_APPRECIATION[city]
        assert trend.reliable
        # Noisy data: accept the right neighbourhood, not the exact value.
        assert abs(trend.annual_pct - truth) < 0.03, (
            f"{city}: fitted {trend.annual_pct:.3f} vs truth {truth}"
        )


def test_trend_unreliable_on_tiny_sample():
    repo = _repo(n=2000)
    few = repo.city_sales("Calgary")[:5]
    trend = estimate_trend("Calgary", few)
    assert not trend.reliable
    assert trend.annual_pct == 0.0


def test_generator_is_deterministic_per_seed():
    a = generate(n=50, seed=1, end_date=date(2026, 6, 1))
    b = generate(n=50, seed=1, end_date=date(2026, 6, 1))
    assert a == b
