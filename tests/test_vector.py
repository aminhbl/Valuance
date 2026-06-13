"""Vector retrieval tests — a deterministic fake embedder (bag-of-words
hashed onto fixed dimensions) stands in for the OpenAI API, so cosine
ranking behaves semantically for token overlap without any network."""

import hashlib
import re
from pathlib import Path

from comp_agent.rag.retriever import Bm25Retriever, Chunk, load_corpus
from comp_agent.rag.vector import VectorRetriever, build_retriever

KNOWLEDGE_DIR = Path(__file__).resolve().parents[1] / "knowledge"


class FakeEmbedder:
    model = "fake-embed"

    def __init__(self):
        self.batches = 0

    def embed(self, texts):
        self.batches += 1
        out = []
        for text in texts:
            vec = [0.0] * 64
            for tok in re.findall(r"[a-z0-9]+", text.lower()):
                dim = int(hashlib.md5(tok.encode()).hexdigest(), 16) % 64
                vec[dim] += 1.0
            out.append(vec)
        return out


CHUNKS = [
    Chunk(doc="policy", section="rural", text="rural acreage files require full appraisal"),
    Chunk(doc="policy", section="condo", text="condo special assessment requires holdback"),
    Chunk(doc="outlook", section="calgary", text="calgary detached prices appreciating strongly"),
]


def test_corpus_includes_pdf_pages():
    chunks = load_corpus(KNOWLEDGE_DIR)
    pdf_docs = {c.doc for c in chunks if c.section.startswith("page ")}
    assert "policy-bulletin-2026-01-avm-use" in pdf_docs
    assert "appraisal-excerpt-rocky-view-acreage" in pdf_docs
    assert "market-outlook-2026-q2" in pdf_docs
    # extracted text is real content, not empty shells
    bulletin = " ".join(
        c.text for c in chunks if c.doc == "policy-bulletin-2026-01-avm-use")
    assert "rural" in bulletin.lower()
    # markdown chunks still load alongside
    assert any(c.doc == "lending-guidelines" for c in chunks)


def test_vector_search_ranks_by_similarity():
    retriever = VectorRetriever(CHUNKS, FakeEmbedder(), min_score=0.1)
    hits = retriever.search("rural acreage appraisal")
    assert hits and hits[0].chunk.section == "rural"
    assert all(hits[i].score >= hits[i + 1].score for i in range(len(hits) - 1))


def test_vector_search_returns_empty_for_irrelevant_query():
    retriever = VectorRetriever(CHUNKS, FakeEmbedder(), min_score=0.1)
    assert retriever.search("zzzqqq nonexistent") == []
    assert retriever.search("") == []


def test_embeddings_cached_across_instances(tmp_path):
    cache = tmp_path / "cache.json"
    first = FakeEmbedder()
    VectorRetriever(CHUNKS, first, cache_path=cache)
    assert first.batches == 1
    assert cache.exists()

    second = FakeEmbedder()
    VectorRetriever(CHUNKS, second, cache_path=cache)
    assert second.batches == 0  # corpus came entirely from the cache


def test_query_embedding_failure_falls_back_to_bm25():
    class FlakyEmbedder(FakeEmbedder):
        def __init__(self):
            super().__init__()
            self.fail = False

        def embed(self, texts):
            if self.fail:
                raise ConnectionError("provider down")
            return super().embed(texts)

    embedder = FlakyEmbedder()
    retriever = VectorRetriever(CHUNKS, embedder, min_score=0.1)
    embedder.fail = True
    hits = retriever.search("rural acreage appraisal")
    assert hits and hits[0].chunk.section == "rural"  # BM25 answered


def test_build_retriever_without_key_uses_bm25(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    retriever = build_retriever(KNOWLEDGE_DIR)
    assert isinstance(retriever, Bm25Retriever)
    assert build_retriever(Path("does/not/exist")) is None
