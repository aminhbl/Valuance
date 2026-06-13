"""pgvector integration tests — run only when DATABASE_URL points at a
Postgres with the pgvector extension (e.g. the pgvector/pgvector Docker
image); skipped otherwise so the default suite needs no services.

A dedicated test table keeps these isolated from any real index, and the
fake embedder keeps them off the network."""

import os

import pytest

from test_vector import CHUNKS, FakeEmbedder

DSN = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL not set")

if DSN:
    from comp_agent.rag.pgstore import PgVectorRetriever, _connect, index_corpus

TABLE = "knowledge_chunks_test"


@pytest.fixture
def pg_table():
    with _connect(DSN) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {TABLE}")
    yield TABLE
    with _connect(DSN) as conn:
        conn.execute(f"DROP TABLE IF EXISTS {TABLE}")


@pytest.fixture
def corpus_dir(tmp_path):
    (tmp_path / "policy.md").write_text(
        "# Policy\n## rural\nrural acreage files require full appraisal\n"
        "## condo\ncondo special assessment requires holdback\n",
        encoding="utf-8")
    (tmp_path / "outlook.md").write_text(
        "# Outlook\n## calgary\ncalgary detached prices appreciating strongly\n",
        encoding="utf-8")
    return tmp_path


def test_index_then_search(pg_table, corpus_dir):
    embedder = FakeEmbedder()
    stats = index_corpus(corpus_dir, DSN, embedder=embedder, table=pg_table)
    assert stats.embedded == 3 and stats.reused == 0 and stats.deleted == 0

    retriever = PgVectorRetriever(DSN, embedder=FakeEmbedder(),
                                  min_score=0.1, table=pg_table)
    hits = retriever.search("rural acreage appraisal")
    assert hits and hits[0].chunk.section == "rural"
    assert hits[0].chunk.doc == "policy"
    assert retriever.search("zzzqqq nonexistent") == []


def test_reindex_is_idempotent_and_prunes_stale(pg_table, corpus_dir):
    index_corpus(corpus_dir, DSN, embedder=FakeEmbedder(), table=pg_table)

    second = FakeEmbedder()
    stats = index_corpus(corpus_dir, DSN, embedder=second, table=pg_table)
    assert stats.embedded == 0 and stats.reused == 3
    assert second.batches == 0  # nothing re-embedded

    (corpus_dir / "outlook.md").unlink()
    stats = index_corpus(corpus_dir, DSN, embedder=FakeEmbedder(), table=pg_table)
    assert stats.deleted == 1 and stats.reused == 2


def test_retriever_refuses_empty_index(pg_table, corpus_dir):
    index_corpus(corpus_dir, DSN, embedder=FakeEmbedder(), table=pg_table)
    with _connect(DSN) as conn:
        conn.execute(f"DELETE FROM {pg_table}")
    with pytest.raises(RuntimeError, match="index-knowledge"):
        PgVectorRetriever(DSN, embedder=FakeEmbedder(), table=pg_table)
