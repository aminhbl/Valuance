# Valuance, AI Comp-Analysis Agent


Link to Loom : [https://www.loom.com/share/bc024adc835a4d36bcab41f01390fb65](https://www.loom.com/share/bc024adc835a4d36bcab41f01390fb65)

An AI agent that automates **comparable-sales analysis** for residential
underwriting. Given a subject property, it finds recent comparable sales,
applies itemized dollar adjustments, reconciles them into a value range
with a confidence grade, and produces an audit-ready report, on screen,
in markdown, and as an appraisal-style PDF. When the evidence is too thin
to defend a number, it refuses to issue one and says exactly what to do
instead.

```
estimate: $1,078,623   confidence: medium   comps: 7   tier: 1 of 3
report:   reports/128_aspen_dr_sw_calgary.md (+ .pdf)
```

---

## 1. The problem

A lender financing home builders has to underwrite **what a property is
worth** before backing each loan. The bottleneck in that workflow is
*comparable-sales analysis*; "comps":

1. pull recent sales near the subject from several sources,
2. judge which are genuinely comparable,
3. adjust each one for differences (size, age, beds, garage, market drift),
4. reconcile the adjusted prices into a defensible value, and
5. **defend that number in the credit file.**

Today this is manual, multi-source, and slow, hours of skilled work per
deal, and the quality depends on who did it and how rushed they were. The
brief: use AI to automate this.

What I took the *real* job to be, beyond "produce a number":

- **It has to be defensible.** The output lands in a credit file. Every
  figure must be explainable and reproducible, not a black-box guess.
- **It has to know its limits.** A confident-looking value built on two
  weak comps is exactly the output that gets a lender hurt. Knowing when
  *not* to answer is part of the job.
- **It has to speak the underwriter's language**, cite policy, flag
  risk, escalate, so it augments the human rather than replacing the
  judgment.

So I optimized for **judgment and auditability**, not just for generating
a plausible estimate.

## 2. The approach

### 2.1 The one design rule: numbers are deterministic, words are generated

Every architectural decision follows from a single split:

- **Numbers, pure Python, fully deterministic.** Comp selection,
  similarity scoring, dollar adjustments, outlier trimming, reconciliation,
  and confidence grading are plain code over structured records. The same
  subject and dataset always produce the same value, and every dollar
  figure traces back to a config table the lending team can review.
- **Words, an LLM agent.** The model chooses the *search strategy*, reads
  the engine's structured outputs, retrieves lending-policy context, and
  writes the analyst narrative. **It never computes or alters a number**,
  the prompt forbids it, and structurally the narrative is produced *after*
  the valuation is already final.

Why: an LLM that invents an adjustment is a liability in a credit file; a
deterministic engine that can't explain itself is unauditable. Splitting
the work this way gives each side the job it's actually good at, and means
the AI is *additive*, never load-bearing for the value itself.

```
subject.json ──► LLM agent (function calling, gpt-5.1)
                   │  search_comps(tier)           decides search strategy
                   │  get_market_trend()           reads, never computes
                   │  compute_valuation(tier)      one call, numbers final
                   │  search_lending_context(q)    RAG (narrative only)
                   ▼
       ┌─ numbers ──────────────────────────┐   ┌─ words ───────────────────┐
       │ Deterministic engine (pure Python) │   │ Knowledge corpus          │
       │  repository → scoring → market →   │   │  *.md + *.pdf, embedded   │
       │  adjustments → valuation           │   │  pgvector / in-memory /   │
       └────────────────────────────────────┘   │  BM25 fallback ladder     │
                   ▼                            └───────────────────────────┘
   ValuationResult + narrative ──► web UI · markdown report · PDF report
```

### 2.2 The deterministic engine

Five stages, all driven by a single `config.py` (every knob, tiers,
dollar values, thresholds, lives there so the lending team can tune the
model without touching engine code):

- **Search ladder.** Hard filters (same city, same property type, plus
  per-tier limits on distance / recency / size), strict to wide:

  | Tier | Radius | Max sale age | Size band |
  |------|--------|--------------|-----------|
  | 1 | 2 km | 180 days | ±20% sqft |
  | 2 | 5 km | 270 days | ±25% sqft |
  | 3 | 10 km | 365 days | ±35% sqft |

  Start at tier 1; widen only if a tier can't yield the minimum of 3
  comps. Every widening is flagged and caps confidence below HIGH.

- **Similarity scoring.** Survivors ranked 0–1 across nine weighted
  components (distance and size dominate, matching how appraisers think);
  top 8 kept, component scores stored so a reviewer can see *why* a comp
  ranked where it did.

- **Market trend.** An OLS fit on the city's price-per-sqft over time
  gives an annual appreciation rate used for time adjustments. Below 30
  sales it marks *itself* unreliable and skips the time adjustment rather
  than pretending.

- **Adjustments.** Each comp's price is restated as the subject through
  itemized dollar adjustments, market-time, size (at a *marginal* $/sqft),
  beds, baths, garage, basement, age, each carrying a one-line rationale
  that flows into every report.

- **Reconciliation, outliers, confidence.** MAD-based outlier trimming;
  similarity-weighted mean for the estimate; a spread-based range floored
  at ±2.5% (no false precision); and a confidence grade,
  **HIGH / MEDIUM / LOW / INSUFFICIENT**, from comp count, similarity,
  spread, adjustment magnitude, and tier. **INSUFFICIENT issues no value**
  and escalates to a full third-party appraisal.

(Exact weights, dollar values, and thresholds are in `PROJECT.md` §5 and in
`config.py`.)

### 2.3 The agent

A manual function-calling loop around the OpenAI API (default `gpt-5.1`),
chosen over an SDK helper so iterations are capped, every tool call is
logged for the audit trail, and the engine's structured result is recovered
regardless of what the model writes. Four provider-neutral tools; the system
prompt enforces the contract, start strict and widen only when short, call
`compute_valuation` exactly once, and **state no number that didn't come
verbatim from a tool result.** If the agent errors, stalls, refuses, or
returns an empty narrative, the caller falls back to the deterministic
pipeline, the valuation always completes.

### 2.4 Retrieval (RAG), for words only

Unstructured lending knowledge (guidelines, deal memos, market notes, plus
PDF documents like appraisal excerpts and policy bulletins) is chunked
(markdown by section, PDFs by page), embedded with `text-embedding-3-small`,
and retrieved to ground the narrative. It runs on **Postgres + pgvector**
when available, an **in-memory vector index** otherwise, and falls all the
way back to keyword **BM25** with no API key at all, same `Retriever`
protocol behind all three. Retrieved chunks carry citations
(*doc § section*) and feed the **narrative only**, they can never reach the
valuation math. This is what lets the agent write *"per lending guidelines
§ Rural, this file requires a full appraisal"* instead of generic prose.

### 2.5 Degrades gracefully, never fails the valuation

| Missing / broken | Behaviour |
|---|---|
| No `OPENAI_API_KEY` | Deterministic engine + BM25 retrieval; no narrative |
| Agent errors / stalls / refuses | Fall back to deterministic pipeline; flag explains |
| Postgres down | In-memory vector index takes over at startup |
| Embedding call fails mid-session | Per-query fallback to BM25 |
| Too few comparables | INSUFFICIENT, no value issued, manual-review escalation |
| Sparse market data | Trend marked unreliable; time adjustment skipped + flagged |

### 2.6 A note on the data

The dataset is **synthetic**, ~3,000 Alberta residential sales (Calgary
and Edmonton) shaped like an Alberta MLS (Pillar 9) feed, generated with a
fixed seed so runs are reproducible. All data access goes through a
`SalesRepository` protocol, which is the production swap point: a real
Pillar 9 feed, land-titles transfers, or the lender's own closed-deal
history would implement the same interface with nothing downstream
changing.

## 3. How to run it

### Prerequisites
- Python ≥ 3.10
- An `OPENAI_API_KEY` for the AI narrative and embeddings
- Docker, for the pgvector knowledge index

### Install
```bash
pip install -r requirements.txt  
```
The code runs from `src/` without a packaging step — put it on the path
once per shell:
```bash
export PYTHONPATH=src          # macOS / Linux
$env:PYTHONPATH = "src"        # Windows PowerShell
```
(then the `python -m comp_agent ...` commands below work from the repo root.)

### Generate the dataset (once)
```bash
python -m comp_agent generate-data        # ~3,000 synthetic Alberta sales
```

### Value a property
```bash
# Deterministic only, no API key needed, identical numbers, no narrative:
python -m comp_agent value examples/subject_calgary_house.json --no-llm --pdf

# Full run with the AI narrative (needs OPENAI_API_KEY in .env or env):
python -m comp_agent value examples/subject_rural_acreage.json --pdf
```
Reports are written to `reports/<address>.md` (and `.pdf` with `--pdf`).

### Run the web UI
```bash
python -m comp_agent serve                # http://127.0.0.1:8000
```
Subject form with quick-load examples, a Leaflet map (subject pin, comp
markers, tier-radius circle), summary cards, escalation banners, the
narrative, a comps table, and a PDF download.

### (Optional) pgvector knowledge index
```bash
pip install -r requirements-pg.txt        # adds psycopg
docker run -d --name valuance-pg -p 5432:5432 \
    -e POSTGRES_PASSWORD=postgres pgvector/pgvector:pg16
# add to .env:  DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres
python -m comp_agent index-knowledge      # chunk → embed → upsert (idempotent)
```
Without this, retrieval uses the in-memory index (with a key) or BM25
(without one) automatically.

### Configuration (`.env`)
```
OPENAI_API_KEY=sk-...                      # optional; enables narrative + embeddings
OPENAI_MODEL=gpt-5.1                       # optional; agent model override
DATABASE_URL=postgresql://...              # optional; enables pgvector retrieval
```

### Tests
```bash
python -m pytest                           # 55 tests
```
52 run with no external services; 3 pgvector integration tests auto-skip
unless `DATABASE_URL` is set. Coverage spans engine math, the search
ladder, adjustments, outlier/confidence behaviour, the agent tool contract,
RAG chunking/ranking (deterministic fake embedder, no network), the API
surface, and PDF generation.

## 4. What I'd build next

Ordered roughly by leverage. The seams for most of these already exist in
the code.

**Calibration & validation (highest leverage).**
- Calibrate the adjustment table and confidence thresholds against
  *historical appraisals* per market, replacing the current defensible
  rules-of-thumb with fitted values.
- Back-test confidence grades against realized sale prices: does "HIGH"
  actually land inside its range often enough? Track estimate-vs-realized
  error, range coverage, and confidence calibration as live metrics.

**Real data behind the repository seam.**
- Wire in a real sales feed (Pillar 9 / land titles) implementing
  `SalesRepository`; add data-quality validation and de-duplication at the
  ingestion boundary.

**Retrieval at scale.**
- Hybrid BM25 + vector search with a reranker; a dedicated vector DB
  (Weaviate / Qdrant) when the corpus grows past what pgvector serves
  comfortably.
- Richer PDF ingestion (paragraph-level chunking with overlap, OCR for
  scanned appraisals), real appraisal documents are messier than the
  synthetic samples.

**Domain coverage.**
- *As-complete* valuation for builder construction draws (the lending case
  closest to this client), value the finished home from plans plus a
  cost-to-complete model.
- Commercial property as a separate adjustment/scoring profile behind the
  same engine shape.

**Productionization.**
- Persist valuations (Postgres), with an audit join from each valuation to
  the comps and policy chunks its narrative cited.
- Run the agent as an async job (it can take 15–60s); add SSO/RBAC for the
  underwriter UI; move the frontend to a build pipeline if it grows.
- Monitoring and alerting on drift in inputs, confidence mix, and
  estimate-vs-realized error.

## 5. Project structure

```
src/comp_agent/
  config.py          every valuation knob (dollar tables, tiers, thresholds)
  schemas.py         Pydantic models shared by all layers
  data/              synthetic generator + SalesRepository seam
  engine/            scoring · market · adjustments · valuation (the numbers)
  agent/             prompts · tools · OpenAI function-calling runner (the words)
  rag/               retriever (BM25) · vector (in-memory) · pgstore (pgvector)
  web/               FastAPI app + static frontend (no build step)
  pdf/               ReportLab builder + matplotlib charts
  report.py          markdown report
  cli.py             generate-data · value · index-knowledge · serve
knowledge/           RAG corpus: *.md notes + *.pdf documents
examples/            subject-property JSON files (the UI's quick-load examples)
scripts/             sample-PDF generator
tests/               55 tests; pg integration auto-skips without DATABASE_URL
PROJECT.md           full engine + architecture walkthrough
```

---

*Valuance is a take-home project built around a synthetic dataset. It is a
decision-support tool, not an appraisal, and does not replace one where
policy or regulation requires it.*
