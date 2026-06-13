"""The agent's tool surface is exercised without any LLM call: ToolSession
must honour its JSON contract, since that's what the model reasons over."""

import json

import pytest

from comp_agent.agent.tools import TOOLS, ToolSession
from comp_agent.report import build_report
from comp_agent.schemas import Confidence

from conftest import make_sale, repo_of


@pytest.fixture
def session(subject):
    sales = [
        make_sale(f"c{i}", price=800_000 + i * 2_000, lat_offset=0.001 * (i + 1), days_ago=15 + i)
        for i in range(6)
    ]
    return ToolSession(subject, repo_of(sales))


def test_tool_schemas_are_wellformed():
    names = {t["name"] for t in TOOLS}
    assert names == {
        "search_comps", "get_market_trend", "compute_valuation", "search_lending_context",
    }
    for tool in TOOLS:
        assert tool["description"]
        assert tool["input_schema"]["type"] == "object"


def test_search_comps_returns_contract_fields(session):
    out = json.loads(session.execute("search_comps", {"tier": 1}))
    assert out["tier"] == 1
    assert out["count"] == len(out["comps"]) > 0
    comp = out["comps"][0]
    assert {"id", "sale_price", "sale_date", "distance_km", "similarity"} <= comp.keys()


def test_market_trend_tool(session):
    out = json.loads(session.execute("get_market_trend", {}))
    assert out["city"] == "Calgary"
    assert "annual_appreciation_pct" in out
    assert out["reliable"] is False  # tiny fixture dataset -> flagged unreliable


def test_compute_valuation_stores_result_for_report(session, subject):
    out = json.loads(session.execute("compute_valuation", {"tier": 1}))
    assert out["point_estimate"] is not None
    assert out["range_low"] < out["point_estimate"] < out["range_high"]
    assert session.last_valuation is not None
    # The structured result renders into a report regardless of the narrative.
    report = build_report(subject, session.last_valuation, narrative=None)
    assert subject.address in report
    assert "Comparable Sales" in report


def test_unknown_tool_raises(session):
    with pytest.raises(ValueError):
        session.execute("send_wire_transfer", {})


def test_insufficient_data_path_via_tools(subject):
    session = ToolSession(subject, repo_of([make_sale("only")]))
    out = json.loads(session.execute("compute_valuation", {"tier": 3}))
    assert out["confidence"] == Confidence.INSUFFICIENT.value
    assert out["point_estimate"] is None
    assert any(f["code"] == "manual_review_required" for f in out["flags"])
