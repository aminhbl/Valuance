from comp_agent import config
from comp_agent.engine.valuation import run_valuation, trim_outliers
from comp_agent.engine.adjustments import adjust_comp
from comp_agent.engine.scoring import search_comps
from comp_agent.schemas import Confidence

from conftest import TODAY, make_sale, repo_of

TIER1 = config.SEARCH_LADDER[0]


def _cluster(subject, prices, **kwargs):
    return [
        make_sale(f"c{i}", price=p, lat_offset=0.001 * (i + 1), days_ago=20 + i, **kwargs)
        for i, p in enumerate(prices)
    ]


def test_tight_cluster_gives_high_confidence_and_sane_range(subject):
    sales = _cluster(subject, [795_000, 800_000, 805_000, 810_000, 798_000, 802_000])
    result = run_valuation(subject, repo_of(sales), as_of=TODAY)
    assert result.confidence == Confidence.HIGH
    assert result.tier_used == 1
    # Estimate should sit inside the cluster, range should bracket it.
    assert 790_000 < result.point_estimate < 815_000
    assert result.range_low < result.point_estimate < result.range_high


def test_wide_spread_lowers_confidence(subject):
    sales = _cluster(subject, [650_000, 800_000, 950_000, 700_000, 900_000])
    result = run_valuation(subject, repo_of(sales), as_of=TODAY)
    assert result.confidence in (Confidence.LOW, Confidence.MEDIUM)
    assert result.confidence != Confidence.HIGH


def test_ladder_widens_when_strict_tier_is_thin(subject):
    # Two comps within tier 1, two more only reachable at tier 2 distance.
    near = _cluster(subject, [800_000, 805_000])
    far = [
        make_sale("far1", price=798_000, lat_offset=0.030),  # ~3.3 km
        make_sale("far2", price=803_000, lat_offset=0.035),
    ]
    result = run_valuation(subject, repo_of(near + far), as_of=TODAY)
    assert result.tier_used == 2
    assert any(f.code == "search_widened" for f in result.flags)
    assert result.confidence != Confidence.HIGH  # widened searches can't be HIGH


def test_no_comps_anywhere_escalates_to_manual_review(subject):
    lonely = [make_sale("only_one")]
    result = run_valuation(subject, repo_of(lonely), as_of=TODAY)
    assert result.confidence == Confidence.INSUFFICIENT
    assert result.point_estimate is None
    review = next(f for f in result.flags if f.code == "manual_review_required")
    assert review.severity.value == "critical"
    assert "appraisal" in review.message  # tells the underwriter what to do next
    assert result.tier_used == len(config.SEARCH_LADDER)


def test_outlier_trimming_drops_extreme_adjusted_price(subject, flat_trend):
    sales = _cluster(subject, [800_000, 805_000, 795_000, 810_000, 798_000, 1_400_000])
    comps = search_comps(subject, sales, TIER1, as_of=TODAY)
    adjusted = [adjust_comp(subject, c, flat_trend) for c in comps]
    kept, n_trimmed = trim_outliers(adjusted)
    assert n_trimmed == 1
    assert all(c.adjusted_price < 1_000_000 for c in kept)


def test_outlier_trimming_skips_small_samples(subject, flat_trend):
    sales = _cluster(subject, [800_000, 805_000, 1_400_000])
    comps = search_comps(subject, sales, TIER1, as_of=TODAY)
    adjusted = [adjust_comp(subject, c, flat_trend) for c in comps]
    kept, n_trimmed = trim_outliers(adjusted)
    assert n_trimmed == 0
    assert len(kept) == 3
