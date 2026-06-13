from comp_agent import config
from comp_agent.engine.scoring import haversine_km, search_comps
from comp_agent.schemas import PropertyType

from conftest import TODAY, make_sale


TIER1 = config.SEARCH_LADDER[0]


def test_haversine_known_distance():
    # Calgary downtown to Edmonton downtown is ~280 km
    d = haversine_km(51.045, -114.057, 53.546, -113.494)
    assert 270 < d < 300


def test_hard_filters_exclude_wrong_type_city_distance_recency(subject):
    candidates = [
        make_sale("ok"),
        make_sale("wrong_type", ptype=PropertyType.TOWNHOUSE),
        make_sale("wrong_city", city="Edmonton"),
        make_sale("too_far", lat_offset=0.20),  # ~22 km
        make_sale("too_old", days_ago=400),
        make_sale("too_big", sqft=int(1850 * 1.5)),
        make_sale("future_sale", days_ago=-10),
    ]
    comps = search_comps(subject, candidates, TIER1, as_of=TODAY)
    assert [c.sale.id for c in comps] == ["ok"]


def test_identical_property_scores_near_one(subject):
    twin = make_sale("twin", lat_offset=0.0, days_ago=1)
    [comp] = search_comps(subject, [twin], TIER1, as_of=TODAY)
    assert comp.similarity > 0.95


def test_closer_and_more_similar_ranks_higher(subject):
    near_twin = make_sale("near_twin", lat_offset=0.001, days_ago=10)
    far_different = make_sale(
        "far_diff", lat_offset=0.015, days_ago=150, sqft=2100, beds=3, garage=0
    )
    comps = search_comps(subject, [near_twin, far_different], TIER1, as_of=TODAY)
    assert [c.sale.id for c in comps] == ["near_twin", "far_diff"]
    assert comps[0].similarity > comps[1].similarity


def test_caps_at_target_comps(subject):
    candidates = [make_sale(f"c{i}", lat_offset=0.001 * (i + 1)) for i in range(15)]
    comps = search_comps(subject, candidates, TIER1, as_of=TODAY)
    assert len(comps) == config.TARGET_COMPS


def test_similarity_weights_sum_to_one():
    assert abs(sum(config.SIMILARITY_WEIGHTS.values()) - 1.0) < 1e-9
