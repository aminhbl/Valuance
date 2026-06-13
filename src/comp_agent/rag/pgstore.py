"""Postgres + pgvector backed retrieval.

The production-shaped home for the knowledge index: vectors live next to
the rest of the lender's data, ingestion is transactional, and a future
valuations table can JOIN to the chunks its narrative cited. Indexing is
an explicit step (`python -m comp_agent index-knowledge`), not an app
startup side effect — the app only ever reads.

Optional dependency:  pip install "psycopg[binary]"
Local instance:       docker run -d --name valuance-pg -p 5432:5432 \
                          -e POSTGRES_PASSWORD=postgres pgvector/pgvector:pg16
Configuration:        DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres

Rows are keyed by the same content hash as the in-memory cache, so
re-indexing embeds only new or edited chunks and deletes rows whose
source chunk no longer exists (scoped per embedding model). Beyond
pgvector, a dedicated vector database such as Weaviate (or Qdrant) adds
native hybrid BM25+vector search, built-in rerankers, and multi-tenancy —
the protocol seam here is where that swap would happen.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from comp_agent.rag.retriever import Chunk, RetrievedChunk, load_corpus
from comp_agent.rag.vector import MIN_SCORE, Embedder, OpenAIEmbedder, _chunk_key

logger = logging.getLogger("comp_agent.rag")

DEFAULT_TABLE = "knowledge_chunks"
_TABLE_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


def _connect(dsn: str):
    import psycopg  # deferred: optional dependency

    return psycopg.connect(dsn, autocommit=True)


def _vec(vector: list[float]) -> str:
    """pgvector accepts the '[1,2,3]' literal form — no client adapter needed."""
    return "[" + ",".join(f"{x:.8g}" for x in vector) + "]"


def _check_table(table: str) -> str:
    if not _TABLE_RE.match(table):
        raise ValueError(f"invalid table name: {table!r}")
    return table


@dataclass(frozen=True)
class IndexStats:
    embedded: int
    reused: int
    deleted: int


def index_corpus(
    directory: Path,
    dsn: str,
    embedder: Embedder | None = None,
    table: str = DEFAULT_TABLE,
) -> IndexStats:
    """Chunk, embed (new/changed only), upsert, and prune stale rows."""
    table = _check_table(table)
    embedder = embedder or OpenAIEmbedder()
    chunks = load_corpus(directory)
    keys = [_chunk_key(c, embedder.model) for c in chunks]

    with _connect(dsn) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        exists = conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0]
        existing: set[str] = set()
        if exists:
            existing = {
                row[0] for row in conn.execute(
                    f"SELECT id FROM {table} WHERE model = %s", (embedder.model,))
            }

        missing = [i for i, key in enumerate(keys) if key not in existing]
        vectors: list[list[float]] = []
        if missing:
            vectors = embedder.embed([chunks[i].text for i in missing])
            if not exists:
                dim = len(vectors[0])
                conn.execute(f"""
                    CREATE TABLE {table} (
                        id text PRIMARY KEY,
                        doc text NOT NULL,
                        section text NOT NULL,
                        body text NOT NULL,
                        model text NOT NULL,
                        embedding vector({dim}) NOT NULL,
                        indexed_at timestamptz NOT NULL DEFAULT now()
                    )""")
                conn.execute(f"""
                    CREATE INDEX {table}_embedding_idx ON {table}
                    USING hnsw (embedding vector_cosine_ops)""")
            for i, vector in zip(missing, vectors):
                conn.execute(
                    f"""INSERT INTO {table} (id, doc, section, body, model, embedding)
                        VALUES (%s, %s, %s, %s, %s, %s::vector)
                        ON CONFLICT (id) DO NOTHING""",
                    (keys[i], chunks[i].doc, chunks[i].section, chunks[i].text,
                     embedder.model, _vec(vector)),
                )

        deleted = 0
        if exists or missing:
            deleted = conn.execute(
                f"DELETE FROM {table} WHERE model = %s AND NOT (id = ANY(%s))",
                (embedder.model, keys),
            ).rowcount

    return IndexStats(embedded=len(missing), reused=len(keys) - len(missing),
                      deleted=deleted)


class PgVectorRetriever:
    """Cosine search over the pgvector index. Same `Retriever` protocol —
    nothing downstream knows the vectors moved out of process."""

    def __init__(
        self,
        dsn: str,
        embedder: Embedder | None = None,
        min_score: float = MIN_SCORE,
        table: str = DEFAULT_TABLE,
    ):
        self._dsn = dsn
        self._embedder = embedder or OpenAIEmbedder()
        self._min_score = min_score
        self._table = _check_table(table)
        # fail fast at construction so build_retriever can fall back
        with _connect(dsn) as conn:
            count = conn.execute(
                f"SELECT count(*) FROM {self._table} WHERE model = %s",
                (self._embedder.model,)).fetchone()[0]
        if count == 0:
            raise RuntimeError(
                f"{self._table} has no rows for model {self._embedder.model!r} — "
                "run `python -m comp_agent index-knowledge` first")

    def search(self, query: str, k: int = 4) -> list[RetrievedChunk]:
        if not query.strip():
            return []
        try:
            q_vec = _vec(self._embedder.embed([query])[0])
            with _connect(self._dsn) as conn:
                rows = conn.execute(
                    f"""SELECT doc, section, body,
                               1 - (embedding <=> %s::vector) AS score
                        FROM {self._table}
                        WHERE model = %s
                        ORDER BY embedding <=> %s::vector
                        LIMIT %s""",
                    (q_vec, self._embedder.model, q_vec, k),
                ).fetchall()
        except Exception as exc:
            logger.warning("pgvector search failed: %s", exc)
            return []
        return [
            RetrievedChunk(chunk=Chunk(doc=doc, section=section, text=body),
                           score=round(float(score), 4))
            for doc, section, body, score in rows
            if score >= self._min_score
        ]
