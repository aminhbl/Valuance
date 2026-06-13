"""FastAPI app for the underwriter UI.

App-factory pattern so tests can inject a fixture repository. Valuations
are kept in an in-memory store keyed by UUID; persistence, auth (SSO), and
RBAC are deliberate scale items recorded in DECISIONS.md — the API surface
is shaped so adding them doesn't change the contract.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from comp_agent import config, settings
from comp_agent.data.repository import JsonSalesRepository, SalesRepository
from comp_agent.engine.valuation import run_valuation
from comp_agent.rag.retriever import Retriever
from comp_agent.rag.vector import build_retriever
from comp_agent.report import build_report
from comp_agent.schemas import SubjectProperty, ValuationResult

logger = logging.getLogger("comp_agent.web")

STATIC_DIR = Path(__file__).parent / "static"


class ValuationRequest(BaseModel):
    subject: SubjectProperty
    use_llm: bool = True


class ValuationResponse(BaseModel):
    id: str
    subject: SubjectProperty
    result: ValuationResult
    narrative: str | None
    agent_error: str | None
    radius_km: float  # search radius of the tier used, for the map
    report_markdown: str


def create_app(
    repo: SalesRepository | None = None,
    retriever: Retriever | None = None,
) -> FastAPI:
    settings.load_dotenv()
    if repo is None:
        if not settings.DATA_PATH.exists():
            raise RuntimeError(
                "no dataset found — run `python -m comp_agent generate-data` first"
            )
        repo = JsonSalesRepository.from_file(settings.DATA_PATH)
    if retriever is None:
        retriever = build_retriever(settings.KNOWLEDGE_DIR)

    app = FastAPI(title="Valuance — Comp Analysis", version="0.1.0")
    store: dict[str, ValuationResponse] = {}

    @app.middleware("http")
    async def request_id(request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response

    @app.get("/healthz")
    def healthz() -> dict:
        retrieval = {
            "PgVectorRetriever": "pgvector",
            "VectorRetriever": "vector",
            "Bm25Retriever": "bm25",
        }.get(type(retriever).__name__) if retriever else None
        return {
            "status": "ok",
            "llm_configured": bool(os.environ.get("OPENAI_API_KEY")),
            "retrieval": retrieval,
        }

    @app.get("/api/examples")
    def examples() -> list[dict]:
        out = []
        examples_dir = settings.ROOT / "examples"
        if examples_dir.exists():
            for path in sorted(examples_dir.glob("*.json")):
                out.append({
                    "name": path.stem.replace("subject_", "").replace("_", " "),
                    "subject": json.loads(path.read_text(encoding="utf-8")),
                })
        return out

    @app.post("/api/valuations", response_model=ValuationResponse)
    def create_valuation(body: ValuationRequest) -> ValuationResponse:
        print(
            f"[valuation] start: {body.subject.address}, {body.subject.city} "
            f"(use_llm={body.use_llm})", flush=True,
        )
        narrative: str | None = None
        agent_error: str | None = None
        result: ValuationResult | None = None

        if body.use_llm and os.environ.get("OPENAI_API_KEY"):
            from comp_agent.agent.runner import AgentError, run_agent

            try:
                run = run_agent(body.subject, repo, retriever=retriever)
                narrative, result = run.narrative, run.valuation
            except AgentError as exc:
                agent_error = str(exc)
                logger.warning("agent failed, using deterministic pipeline: %s", exc)
            except Exception as exc:  # provider/network errors must not 500 the valuation
                agent_error = f"agent unavailable: {exc}"
                logger.exception("agent call failed")
        elif body.use_llm:
            agent_error = "OPENAI_API_KEY not configured; narrative skipped"

        if result is None:
            result = run_valuation(body.subject, repo)

        vid = uuid.uuid4().hex[:12]
        response = ValuationResponse(
            id=vid,
            subject=body.subject,
            result=result,
            narrative=narrative,
            agent_error=agent_error,
            radius_km=config.SEARCH_LADDER[result.tier_used - 1].radius_km,
            report_markdown=build_report(body.subject, result, narrative),
        )
        store[vid] = response
        return response

    @app.get("/api/valuations/{vid}", response_model=ValuationResponse)
    def get_valuation(vid: str) -> ValuationResponse:
        if vid not in store:
            raise HTTPException(status_code=404, detail="valuation not found")
        return store[vid]

    @app.get("/api/valuations/{vid}/pdf")
    def get_pdf(vid: str) -> Response:
        if vid not in store:
            raise HTTPException(status_code=404, detail="valuation not found")
        record = store[vid]
        from comp_agent.pdf.builder import build_pdf

        pdf = build_pdf(
            record.subject, record.result, record.narrative,
            city_sales=repo.city_sales(record.subject.city),
        )
        filename = f"comp-analysis-{vid}.pdf"
        return Response(
            content=pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
