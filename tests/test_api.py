import pytest
from fastapi.testclient import TestClient

from comp_agent.rag.retriever import Bm25Retriever
from comp_agent.web.app import create_app

from conftest import make_sale, repo_of


@pytest.fixture
def client():
    sales = [
        make_sale(f"c{i}", price=798_000 + i * 3_000, lat_offset=0.001 * (i + 1), days_ago=10 + i)
        for i in range(6)
    ]
    # explicit empty retriever — the default would embed the real corpus
    app = create_app(repo=repo_of(sales), retriever=Bm25Retriever([]))
    return TestClient(app)


SUBJECT = {
    "address": "128 Aspen Dr SW",
    "city": "Calgary",
    "neighbourhood": "Killarney",
    "latitude": 51.031,
    "longitude": -114.125,
    "property_type": "detached",
    "beds": 4,
    "baths": 2.5,
    "sqft": 1850,
    "year_built": 2012,
    "garage_spaces": 2,
    "basement_finished": True,
}


def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_create_valuation_deterministic(client):
    resp = client.post("/api/valuations", json={"subject": SUBJECT, "use_llm": False})
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["point_estimate"] > 0
    assert body["result"]["comps"]
    assert body["radius_km"] > 0
    assert body["narrative"] is None
    assert "X-Request-ID" in resp.headers

    # round-trip via the store
    again = client.get(f"/api/valuations/{body['id']}")
    assert again.status_code == 200
    assert again.json()["id"] == body["id"]


def test_invalid_subject_is_422(client):
    bad = dict(SUBJECT, sqft=-5)
    resp = client.post("/api/valuations", json={"subject": bad, "use_llm": False})
    assert resp.status_code == 422


def test_pdf_download(client):
    vid = client.post(
        "/api/valuations", json={"subject": SUBJECT, "use_llm": False}
    ).json()["id"]
    resp = client.get(f"/api/valuations/{vid}/pdf")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF")


def test_unknown_valuation_404(client):
    assert client.get("/api/valuations/nope").status_code == 404
    assert client.get("/api/valuations/nope/pdf").status_code == 404


def test_index_serves_ui(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Valuance" in resp.text
