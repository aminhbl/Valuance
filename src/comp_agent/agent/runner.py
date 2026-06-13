"""Manual tool-use loop around the OpenAI API.

A manual loop (rather than an SDK helper) so we can cap iterations, log
every tool call for the audit trail, and recover the engine's structured
result from the session regardless of what the model writes. The tool
definitions in `tools.py` are provider-neutral (plain JSON Schema); this
module converts them to OpenAI's function-calling format.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from openai import OpenAI

from comp_agent.agent.prompts import SYSTEM_PROMPT, subject_message
from comp_agent.agent.tools import TOOLS, ToolSession
from comp_agent.data.repository import SalesRepository
from comp_agent.rag.retriever import Retriever
from comp_agent.schemas import SubjectProperty, ValuationResult

MODEL = os.environ.get("OPENAI_MODEL", "gpt-5.1")
MAX_ITERATIONS = 8


class AgentError(RuntimeError):
    """The agent could not complete; the deterministic pipeline still can."""


@dataclass
class AgentRun:
    narrative: str
    valuation: ValuationResult
    tool_calls: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


def _openai_tools() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
            },
        }
        for t in TOOLS
    ]


def run_agent(
    subject: SubjectProperty,
    repo: SalesRepository,
    retriever: Retriever | None = None,
    client: OpenAI | None = None,
    on_progress=None,
) -> AgentRun:
    # Bounded timeout: a hung provider call must fail fast enough for the
    # caller to fall back to the deterministic pipeline.
    client = client or OpenAI(timeout=90.0, max_retries=1)
    session = ToolSession(subject, repo, retriever=retriever)
    progress = on_progress or (lambda msg: None)

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": subject_message(subject.model_dump_json(indent=2))},
    ]
    tool_log: list[dict] = []
    in_tokens = out_tokens = 0
    message = None

    for _ in range(MAX_ITERATIONS):
        response = client.chat.completions.create(
            model=MODEL,
            max_completion_tokens=16000,
            tools=_openai_tools(),
            messages=messages,
        )
        if response.usage:
            in_tokens += response.usage.prompt_tokens
            out_tokens += response.usage.completion_tokens

        message = response.choices[0].message
        if message.refusal:
            raise AgentError(f"model refused the request: {message.refusal}")
        if not message.tool_calls:
            break

        messages.append({
            "role": "assistant",
            "content": message.content,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in message.tool_calls
            ],
        })
        for tc in message.tool_calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = None
            progress(f"agent -> {tc.function.name}({tc.function.arguments})")
            if args is None:
                result, is_error = "tool error: arguments were not valid JSON", True
            else:
                try:
                    result = session.execute(tc.function.name, args)
                    is_error = False
                except Exception as exc:  # surface tool failures to the model
                    result, is_error = f"tool error: {exc}", True
            tool_log.append({"tool": tc.function.name, "input": args, "error": is_error})
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": result,
            })
    else:
        raise AgentError(f"agent did not finish within {MAX_ITERATIONS} iterations")

    if session.last_valuation is None:
        raise AgentError("agent finished without calling compute_valuation")

    narrative = (message.content or "").strip() if message else ""
    if not narrative:
        raise AgentError("agent produced an empty narrative")

    return AgentRun(
        narrative=narrative,
        valuation=session.last_valuation,
        tool_calls=tool_log,
        input_tokens=in_tokens,
        output_tokens=out_tokens,
    )
