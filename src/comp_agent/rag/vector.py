"""Embedding retrieval over the knowledge corpus.

`VectorRetriever` implements the same `Retriever` protocol as
`Bm25Retriever`, so nothing downstream changes. Chunk embeddings are
cached on disk keyed by a content hash, so the corpus is only re-embedded
when a document actually changes. The retriever keeps a BM25 index as a
query-time fallback: if the embedding call fails mid-session (network,
quota), retrieval degrades instead of breaking the agent.

`build_retriever` is the composition root: vector search when an API key
is configured, BM25 otherwise. Retrieved context still feeds the agent's
*narrative only* — it can never reach the valuation math.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from pathlib import Path
from typing import Protocol

from comp_agent.rag.retriever import (
    Bm25Retriever,
    Chunk,
    RetrievedChunk,
    Retriever,
    load_corpus,
)

logger = logging.getLogger("comp_agent.rag")

EMBED_MODEL = os.environ.get("OPENAI_EMBED_MODEL", "text-embedding-3-small")

# Cosine similarity below this is noise for text-embedding-3 models;
# returning nothing beats returning an irrelevant "best match".
MIN_SCORE = 0.25


class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class OpenAIEmbedder:
    def __init__(self, model: str = EMBED_MODEL):
        self.model = model
        self._client = None

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(timeout=30.0, max_retries=1)
        response = self._client.embeddings.create(model=self.model, input=texts)
        return [item.embedding for item in response.data]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


def _chunk_key(chunk: Chunk, model: str) -> str:
    payload = f"{model}\x00{chunk.doc}\x00{chunk.section}\x00{chunk.text}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class VectorRetriever:
    """Cosine search over embedded chunks, with BM25 as query-time fallback."""

    def __init__(
        self,
        chunks: list[Chunk],
        embedder: Embedder,
        cache_path: Path | None = None,
        min_score: float = MIN_SCORE,
    ):
        self._chunks = chunks
        self._embedder = embedder
        self._min_score = min_score
        self._fallback = Bm25Retriever(chunks)
        self._vectors = self._embed_corpus(cache_path)

    def _embed_corpus(self, cache_path: Path | None) -> list[list[float]]:
        cached: dict[str, list[float]] = {}
        if cache_path and cache_path.exists():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                cached = {}

        keys = [_chunk_key(c, self._embedder.model) for c in self._chunks]
        missing = [i for i, key in enumerate(keys) if key not in cached]
        if missing:
            embedded = self._embedder.embed([self._chunks[i].text for i in missing])
            for i, vector in zip(missing, embedded):
                cached[keys[i]] = vector
            if cache_path:
                # keep only live keys so stale entries don't accumulate
                cache_path.write_text(
                    json.dumps({k: cached[k] for k in keys}), encoding="utf-8")
        return [cached[k] for k in keys]

    def search(self, query: str, k: int = 4) -> list[RetrievedChunk]:
        if not query.strip() or not self._chunks:
            return []
        try:
            q_vec = self._embedder.embed([query])[0]
        except Exception as exc:
            logger.warning("query embedding failed, falling back to BM25: %s", exc)
            return self._fallback.search(query, k)
        results = [
            RetrievedChunk(chunk=c, score=round(score, 4))
            for c, v in zip(self._chunks, self._vectors)
            if (score := _cosine(q_vec, v)) >= self._min_score
        ]
        results.sort(key=lambda r: r.score, reverse=True)
        return results[:k]


def build_retriever(
    directory: Path, cache_path: Path | None = None
) -> Retriever | None:
    """Composition root, best available first: pgvector (DATABASE_URL set and
    indexed) -> in-memory vector (API key) -> BM25 (always works)."""
    if not directory.exists():
        return None
    dsn = os.environ.get("DATABASE_URL")
    if dsn and os.environ.get("OPENAI_API_KEY"):
        try:
            from comp_agent.rag.pgstore import PgVectorRetriever

            retriever = PgVectorRetriever(dsn)
            logger.info("pgvector retrieval (%s)", EMBED_MODEL)
            return retriever
        except Exception as exc:
            logger.warning("pgvector unavailable (%s); falling back", exc)
    chunks = load_corpus(directory)
    if not chunks:
        return None
    if os.environ.get("OPENAI_API_KEY"):
        if cache_path is None:
            cache_path = directory / ".embedding-cache.json"
        try:
            retriever = VectorRetriever(chunks, OpenAIEmbedder(), cache_path=cache_path)
            logger.info("vector retrieval over %d chunks (%s)", len(chunks), EMBED_MODEL)
            return retriever
        except Exception as exc:  # corpus embedding failed — degrade, don't die
            logger.warning("corpus embedding failed, using BM25: %s", exc)
    return Bm25Retriever(chunks)
