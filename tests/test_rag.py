"""Retrieval tests run against the real knowledge corpus in /knowledge —
the assertions are about behaviour (the right section surfaces for a
realistic query), so corpus edits that break them should break them."""

import json
from pathlib import Path

import pytest

from comp_agent.agent.tools import ToolSession
from comp_agent.rag.retriever import Bm25Retriever, load_corpus

from conftest import make_sale, repo_of

KNOWLEDGE_DIR = Path(__file__).resolve().parents[1] / "knowledge"


@pytest.fixture(scope="module")
def retriever() -> Bm25Retriever:
    return Bm25Retriever.from_directory(KNOWLEDGE_DIR)


def test_corpus_chunks_by_section():
    chunks = load_corpus(KNOWLEDGE_DIR)
    assert len(chunks) >= 10
    assert all(c.doc and c.section and c.text for c in chunks)
    # One chunk per `##` heading, headings preserved as section names.
    sections = {c.section for c in chunks if c.doc == "lending-guidelines"}
    assert "Rural and Acreage Properties" in sections


def test_rural_query_surfaces_rural_policy_first(retriever):
    hits = retriever.search("rural acreage appraisal policy")
    assert hits, "expected at least one hit"
    top_sources = [(h.chunk.doc, h.chunk.section) for h in hits[:2]]
    assert ("lending-guidelines", "Rural and Acreage Properties") in top_sources


def test_condo_query_finds_special_assessment_context(retriever):
    hits = retriever.search("condo special assessment")
    texts = " ".join(h.chunk.text for h in hits)
    assert "special assessment" in texts.lower()


def test_irrelevant_query_returns_empty_not_noise(retriever):
    assert retriever.search("zzzqqq nonexistent") == []
    assert retriever.search("") == []


def test_results_ranked_and_capped(retriever):
    hits = retriever.search("comparable selection adjustment", k=3)
    assert len(hits) <= 3
    assert all(hits[i].score >= hits[i + 1].score for i in range(len(hits) - 1))


def test_lending_context_tool_contract(subject, retriever):
    session = ToolSession(subject, repo_of([make_sale("c1")]), retriever=retriever)
    out = json.loads(session.execute("search_lending_context", {"query": "rural acreage"}))
    assert out["results"]
    first = out["results"][0]
    assert {"source", "relevance", "text"} <= first.keys()
    assert "§" in first["source"]  # citations are doc § section


def test_lending_context_tool_degrades_without_corpus(subject):
    session = ToolSession(subject, repo_of([make_sale("c1")]), retriever=None)
    out = json.loads(session.execute("search_lending_context", {"query": "anything"}))
    assert out["results"] == []
    assert "note" in out
