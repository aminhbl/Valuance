"""Retrieval over the unstructured knowledge corpus (guidelines, deal notes,
market notes).

This is the words-side counterpart of `SalesRepository`: `Retriever` is the
protocol, and the default implementation is plain-Python BM25 over
markdown sections. BM25 is chosen deliberately — it is deterministic,
dependency-free, and its relevance scores are explainable (term overlap),
which matches this project's auditability posture. Swapping in embedding
retrieval (e.g. Voyage AI + a vector store) at scale means implementing the
same protocol; nothing downstream changes.

Retrieved context feeds the agent's *narrative only*. It can never reach
the valuation math.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by for from has in is it its of on or the to was with".split()
)

# Standard BM25 parameters (Robertson et al.); not worth tuning at this corpus size.
_K1 = 1.5
_B = 0.75


@dataclass(frozen=True)
class Chunk:
    doc: str       # source document title (file stem)
    section: str   # markdown heading the chunk came from
    text: str


@dataclass(frozen=True)
class RetrievedChunk:
    chunk: Chunk
    score: float


class Retriever(Protocol):
    def search(self, query: str, k: int = 4) -> list[RetrievedChunk]:
        ...


def _tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS]


def load_corpus(directory: Path) -> list[Chunk]:
    """Load markdown (one chunk per `##` section) and PDF (one per page) files."""
    chunks: list[Chunk] = []
    for path in sorted(directory.glob("*.md")):
        doc = path.stem
        section = doc
        body: list[str] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                if body and "".join(body).strip():
                    chunks.append(Chunk(doc=doc, section=section, text="\n".join(body).strip()))
                section = line[3:].strip()
                body = []
            elif line.startswith("# "):
                continue  # document title, not a section
            else:
                body.append(line)
        if body and "".join(body).strip():
            chunks.append(Chunk(doc=doc, section=section, text="\n".join(body).strip()))
    chunks.extend(_load_pdfs(directory))
    return chunks


def _load_pdfs(directory: Path) -> list[Chunk]:
    """One chunk per PDF page — page numbers make citations verifiable
    against the source document ("policy-bulletin § page 2")."""
    chunks: list[Chunk] = []
    for path in sorted(directory.glob("*.pdf")):
        from pypdf import PdfReader  # deferred: only needed when PDFs exist

        for i, page in enumerate(PdfReader(path).pages, 1):
            text = (page.extract_text() or "").strip()
            if text:
                chunks.append(Chunk(doc=path.stem, section=f"page {i}", text=text))
    return chunks


class Bm25Retriever:
    def __init__(self, chunks: list[Chunk]):
        self._chunks = chunks
        # Headings carry strong signal ("Rural and Acreage Properties"), so
        # they are indexed together with the body.
        self._docs_tokens = [_tokenize(f"{c.section}\n{c.text}") for c in chunks]
        self._avg_len = (
            sum(len(t) for t in self._docs_tokens) / len(self._docs_tokens)
            if self._docs_tokens else 0.0
        )
        self._df: dict[str, int] = {}
        for tokens in self._docs_tokens:
            for term in set(tokens):
                self._df[term] = self._df.get(term, 0) + 1

    @classmethod
    def from_directory(cls, directory: Path) -> "Bm25Retriever":
        return cls(load_corpus(directory))

    def _idf(self, term: str) -> float:
        n, df = len(self._chunks), self._df.get(term, 0)
        return math.log((n - df + 0.5) / (df + 0.5) + 1.0)

    def search(self, query: str, k: int = 4) -> list[RetrievedChunk]:
        q_terms = _tokenize(query)
        if not q_terms or not self._chunks:
            return []
        results: list[RetrievedChunk] = []
        for chunk, tokens in zip(self._chunks, self._docs_tokens):
            if not tokens:
                continue
            tf: dict[str, int] = {}
            for t in tokens:
                tf[t] = tf.get(t, 0) + 1
            norm = _K1 * (1 - _B + _B * len(tokens) / self._avg_len)
            score = sum(
                self._idf(t) * tf[t] * (_K1 + 1) / (tf[t] + norm)
                for t in q_terms if t in tf
            )
            if score > 0:
                results.append(RetrievedChunk(chunk=chunk, score=round(score, 4)))
        results.sort(key=lambda r: r.score, reverse=True)
        return results[:k]
