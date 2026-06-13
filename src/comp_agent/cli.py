"""CLI entry point.

    python -m comp_agent generate-data [--n 3000] [--seed 42]
    python -m comp_agent value examples/subject_calgary_house.json [--no-llm]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from comp_agent.data.generator import write_dataset
from comp_agent.data.repository import JsonSalesRepository
from comp_agent.engine.valuation import run_valuation
from comp_agent.report import build_report
from comp_agent.schemas import SubjectProperty

from comp_agent.settings import DATA_PATH, ENV_PATH, KNOWLEDGE_DIR, REPORTS_DIR, load_dotenv


def _cmd_generate(args: argparse.Namespace) -> int:
    n = write_dataset(DATA_PATH, n=args.n, seed=args.seed)
    print(f"wrote {n} sales to {DATA_PATH}")
    return 0


def _cmd_value(args: argparse.Namespace) -> int:
    if not DATA_PATH.exists():
        print("no dataset found — run `python -m comp_agent generate-data` first", file=sys.stderr)
        return 1
    subject = SubjectProperty.model_validate_json(Path(args.subject).read_text(encoding="utf-8"))
    repo = JsonSalesRepository.from_file(DATA_PATH)

    narrative = None
    use_agent = not args.no_llm
    if use_agent and not os.environ.get("OPENAI_API_KEY"):
        print("OPENAI_API_KEY not set (env or .env) — falling back to --no-llm mode",
              file=sys.stderr)
        use_agent = False

    if use_agent:
        from comp_agent.agent.runner import AgentError, run_agent
        from comp_agent.rag.vector import build_retriever

        retriever = build_retriever(KNOWLEDGE_DIR)
        try:
            run = run_agent(subject, repo, retriever=retriever,
                            on_progress=lambda m: print(f"  {m}"))
            narrative, result = run.narrative, run.valuation
            print(f"  agent done ({run.input_tokens} in / {run.output_tokens} out tokens)")
        except AgentError as exc:
            print(f"agent failed ({exc}) — falling back to deterministic pipeline", file=sys.stderr)
            result = run_valuation(subject, repo)
    else:
        result = run_valuation(subject, repo)

    report = build_report(subject, result, narrative)
    out = Path(args.out) if args.out else REPORTS_DIR / (
        re.sub(r"[^A-Za-z0-9]+", "_", f"{subject.address}_{subject.city}").strip("_").lower()
        + ".md"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")

    if args.pdf:
        from comp_agent.pdf.builder import build_pdf

        pdf_path = out.with_suffix(".pdf")
        pdf_path.write_bytes(build_pdf(
            subject, result, narrative, city_sales=repo.city_sales(subject.city),
        ))
        print(f"pdf: {pdf_path}")

    point = f"${result.point_estimate:,}" if result.point_estimate else "n/a"
    print(f"\nestimate: {point}  confidence: {result.confidence.value}  "
          f"comps: {len(result.comps)}  tier: {result.tier_used}")
    print(f"report: {out}")
    return 0


def _cmd_index_knowledge(args: argparse.Namespace) -> int:
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        print("DATABASE_URL not set (env or .env) — see rag/pgstore.py for setup",
              file=sys.stderr)
        return 1
    if not os.environ.get("OPENAI_API_KEY"):
        print("OPENAI_API_KEY not set — embeddings require it", file=sys.stderr)
        return 1
    from comp_agent.rag.pgstore import index_corpus

    stats = index_corpus(KNOWLEDGE_DIR, dsn)
    print(f"indexed {KNOWLEDGE_DIR} -> pgvector: "
          f"{stats.embedded} embedded, {stats.reused} unchanged, {stats.deleted} pruned")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "comp_agent.web.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ENV_PATH)
    parser = argparse.ArgumentParser(prog="comp_agent")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate-data", help="generate the synthetic Alberta sales dataset")
    gen.add_argument("--n", type=int, default=3000)
    gen.add_argument("--seed", type=int, default=42)
    gen.set_defaults(func=_cmd_generate)

    val = sub.add_parser("value", help="value a subject property and write a report")
    val.add_argument("subject", help="path to a subject-property JSON file")
    val.add_argument("--no-llm", action="store_true",
                     help="deterministic pipeline only (no narrative, no API key needed)")
    val.add_argument("--out", help="report output path (default: reports/<address>.md)")
    val.add_argument("--pdf", action="store_true", help="also write the underwriter PDF")
    val.set_defaults(func=_cmd_value)

    idx = sub.add_parser("index-knowledge",
                         help="(re)index knowledge/ into the pgvector store")
    idx.set_defaults(func=_cmd_index_knowledge)

    srv = sub.add_parser("serve", help="run the underwriter web UI")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8000)
    srv.set_defaults(func=_cmd_serve)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
