from comp_agent import config
from comp_agent.engine.adjustments import adjust_comp
from comp_agent.engine.market import time_adjustment
from comp_agent.engine.scoring import search_comps
from comp_agent.schemas import MarketTrend

from conftest import TODAY, make_sale

TIER1 = config.SEARCH_LADDER[0]


def _adjusted(subject, sale, trend):
    [comp] = search_comps(subject, [sale], TIER1, as_of=TODAY)
    return adjust_comp(subject, comp, trend)


def test_identical_comp_needs_no_feature_adjustments(subject, flat_trend):
    twin = make_sale("twin")
    adj = _adjusted(subject, twin, flat_trend)
    assert adj.adjustments == []
    assert adj.adjusted_price == twin.sale_price


def test_inferior_comp_adjusted_upward(subject, flat_trend):
    # Comp lacks a bedroom, a garage space, and the finished basement.
    weaker = make_sale("weaker", beds=3, garage=1, basement=False)
    adj = _adjusted(subject, weaker, flat_trend)
    expected = (
        config.BEDROOM_VALUE + config.GARAGE_SPACE_VALUE + config.FINISHED_BASEMENT_VALUE
    )
    assert adj.adjusted_price == weaker.sale_price + expected


def test_superior_comp_adjusted_downward_symmetrically(subject, flat_trend):
    better = make_sale("better", beds=5, garage=3)
    adj = _adjusted(subject, better, flat_trend)
    assert adj.adjusted_price == better.sale_price - (
        config.BEDROOM_VALUE + config.GARAGE_SPACE_VALUE
    )


def test_size_adjustment_uses_marginal_ppsf(subject, flat_trend):
    smaller = make_sale("smaller", sqft=1750)  # 100 sqft below subject
    adj = _adjusted(subject, smaller, flat_trend)
    size = next(a for a in adj.adjustments if a.feature == "size")
    assert size.amount == round(100 * flat_trend.median_ppsf * config.MARGINAL_PPSF_FRACTION)


def test_year_built_adjustment_is_capped(subject, flat_trend):
    old = make_sale("old", year_built=1950)  # 62 years older than subject
    adj = _adjusted(subject, old, flat_trend)
    year = next(a for a in adj.adjustments if a.feature == "year_built")
    assert year.amount == config.AGE_ADJUSTMENT_CAP


def test_time_adjustment_moves_old_sale_with_market():
    trend = MarketTrend(
        city="Calgary", annual_pct=0.06, median_ppsf=420.0, n_sales=100, reliable=True
    )
    # one year old in a +6%/yr market -> +6% of price
    assert time_adjustment(800_000, 365, trend) == 48_000
    # unreliable trends apply nothing
    trend_bad = trend.model_copy(update={"reliable": False})
    assert time_adjustment(800_000, 365, trend_bad) == 0


def test_high_gross_adjustment_is_flagged(subject, flat_trend):
    # Wildly different comp: many features off -> gross ratio above guideline.
    rough = make_sale(
        "rough", price=300_000, beds=2, baths=1.0, garage=0, basement=False,
        year_built=1960, sqft=1550,
    )
    adj = _adjusted(subject, rough, flat_trend)
    assert adj.gross_adjustment_ratio > config.MAX_GROSS_ADJUSTMENT_RATIO
    flag = next(f for f in adj.flags if f.code == "high_adjustment")
    assert flag.severity.value == "warning"
    assert "guideline" in flag.message
