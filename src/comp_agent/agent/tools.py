"""Tool surface exposed to the agent.

Four deliberately narrow tools. Three wrap the deterministic engine; the
fourth retrieves unstructured lending context (guidelines, deal notes) for
the narrative. The agent never computes a dollar figure itself — it chooses
search strategy, reads the engine's output, and explains it. `ToolSession`
keeps the per-valuation state (subject, repo, trend, last result) so tool
calls stay cheap.
"""

from __future__ import annotations

import json

from comp_agent import config
from comp_agent.data.repository import SalesRepository
from comp_agent.engine.market import estimate_trend
from comp_agent.engine.scoring import search_comps
from comp_agent.engine.valuation import value_at_tier
from comp_agent.rag.retriever import Retriever
from comp_agent.schemas import SubjectProperty, ValuationResult

TOOLS = [
    {
        "name": "search_comps",
        "description": (
            "Search recent sales comparable to the subject property at a given "
            "search tier. Call this first with tier 1 (strict: 2km radius, 6-month "
            "lookback). Only move to tier 2 or 3 if the current tier returns fewer "
            "than 3 comps. Returns the matching comps with similarity scores."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "tier": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 3,
                    "description": (
                        "1 = strict (2km, 6mo, ±20% sqft); "
                        "2 = widened (5km, 9mo, ±25% sqft); "
                        "3 = widest (10km, 12mo, ±35% sqft)"
                    ),
                },
            },
            "required": ["tier"],
        },
    },
    {
        "name": "get_market_trend",
        "description": (
            "Get the estimated annual price trend and median $/sqft for the "
            "subject's city, fitted from the sales dataset. Call this once before "
            "writing the market-context section of your narrative."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "search_lending_context",
        "description": (
            "Search Valuance's knowledge base — lending guidelines, past deal "
            "notes, and neighbourhood/market notes — for context relevant to this "
            "file. Call this before writing your narrative whenever the subject "
            "is rural/acreage, a condo/apartment, in a neighbourhood you should "
            "know about, or whenever the valuation carries flags or LOW/"
            "INSUFFICIENT confidence (policy dictates escalation steps). Use "
            "short keyword queries like 'rural acreage policy' or 'Killarney "
            "infill'. Results inform your narrative ONLY — never the numbers."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Keyword query, e.g. 'condo special assessment policy'",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "compute_valuation",
        "description": (
            "Run the full deterministic valuation at a given tier: dollar "
            "adjustments on every comp, outlier trimming, similarity-weighted "
            "reconciliation, confidence grading, and risk flags. Call this exactly "
            "once, with the lowest tier that search_comps showed has at least 3 "
            "comps. The numbers it returns are final — never recalculate them."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "tier": {"type": "integer", "minimum": 1, "maximum": 3},
            },
            "required": ["tier"],
        },
    },
]


class ToolSession:
    def __init__(
        self,
        subject: SubjectProperty,
        repo: SalesRepository,
        retriever: Retriever | None = None,
    ):
        self.subject = subject
        self.repo = repo
        self.retriever = retriever
        self.trend = estimate_trend(subject.city, repo.city_sales(subject.city))
        self.last_valuation: ValuationResult | None = None

    def execute(self, name: str, tool_input: dict) -> str:
        if name == "search_comps":
            return self._search(int(tool_input["tier"]))
        if name == "get_market_trend":
            return self._market_trend()
        if name == "search_lending_context":
            return self._lending_context(str(tool_input["query"]))
        if name == "compute_valuation":
            return self._valuation(int(tool_input["tier"]))
        raise ValueError(f"unknown tool: {name}")

    def _lending_context(self, query: str) -> str:
        if self.retriever is None:
            return json.dumps({"results": [], "note": "no knowledge base loaded"})
        hits = self.retriever.search(query, k=4)
        return json.dumps({
            "query": query,
            "results": [
                {
                    "source": f"{h.chunk.doc} § {h.chunk.section}",
                    "relevance": h.score,
                    "text": h.chunk.text,
                }
                for h in hits
            ],
        })

    def _search(self, tier: int) -> str:
        tier_cfg = config.SEARCH_LADDER[tier - 1]
        candidates = self.repo.candidates(self.subject.city, self.subject.property_type)
        comps = search_comps(self.subject, candidates, tier_cfg)
        return json.dumps({
            "tier": tier,
            "count": len(comps),
            "min_comps_required": config.MIN_COMPS,
            "comps": [
                {
                    "id": c.sale.id,
                    "address": c.sale.address,
                    "neighbourhood": c.sale.neighbourhood,
                    "sale_price": c.sale.sale_price,
                    "sale_date": c.sale.sale_date.isoformat(),
                    "sqft": c.sale.sqft,
                    "beds": c.sale.beds,
                    "baths": c.sale.baths,
                    "distance_km": c.distance_km,
                    "similarity": c.similarity,
                }
                for c in comps
            ],
        })

    def _market_trend(self) -> str:
        return json.dumps({
            "city": self.trend.city,
            "annual_appreciation_pct": round(self.trend.annual_pct * 100, 2),
            "median_price_per_sqft": round(self.trend.median_ppsf, 2),
            "n_sales_in_fit": self.trend.n_sales,
            "reliable": self.trend.reliable,
        })

    def _valuation(self, tier: int) -> str:
        result = value_at_tier(self.subject, self.repo, tier - 1, self.trend)
        self.last_valuation = result
        return json.dumps({
            "point_estimate": result.point_estimate,
            "range_low": result.range_low,
            "range_high": result.range_high,
            "confidence": result.confidence.value,
            "tier_used": result.tier_used,
            "flags": [f.model_dump(mode="json") for f in result.flags],
            "comps": [
                {
                    "id": c.comp.sale.id,
                    "address": c.comp.sale.address,
                    "sale_price": c.comp.sale.sale_price,
                    "adjusted_price": c.adjusted_price,
                    "gross_adjustment_ratio": c.gross_adjustment_ratio,
                    "similarity": c.comp.similarity,
                    "adjustments": [
                        {"feature": a.feature, "amount": a.amount, "rationale": a.rationale}
                        for a in c.adjustments
                    ],
                }
                for c in result.comps
            ],
        })
