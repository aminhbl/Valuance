from comp_agent.engine.valuation import run_valuation
from comp_agent.pdf import charts
from comp_agent.pdf.builder import _pdf_safe, build_pdf

from conftest import TODAY, make_sale, repo_of

PNG_MAGIC = b"\x89PNG"


def _valuation(subject):
    sales = [
        make_sale(f"c{i}", price=795_000 + i * 4_000, lat_offset=0.001 * (i + 1), days_ago=15 + i)
        for i in range(6)
    ]
    repo = repo_of(sales)
    return run_valuation(subject, repo, as_of=TODAY), repo


def test_charts_render_png(subject):
    result, repo = _valuation(subject)
    assert charts.price_comparison_chart(result).startswith(PNG_MAGIC)
    assert charts.similarity_chart(result).startswith(PNG_MAGIC)
    assert charts.adjustment_waterfall(result.comps[0]).startswith(PNG_MAGIC)
    assert charts.market_trend_chart(
        repo.city_sales("Calgary"), result.market_trend
    ).startswith(PNG_MAGIC)


def test_pdf_builds_with_narrative_and_charts(subject):
    result, repo = _valuation(subject)
    narrative = "## Market Context\nA **rising** market.\n- bullet one\n- bullet two"
    pdf = build_pdf(subject, result, narrative, city_sales=repo.city_sales("Calgary"))
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 50_000  # contains embedded chart images, not just text


def test_pdf_safe_replaces_non_winansi_glyphs():
    # Helvetica can't draw these; they must map to text or vanish, never pass through.
    assert _pdf_safe("tier 1 → tier 2") == "tier 1 -> tier 2"
    assert _pdf_safe("✓ done, ⚠️ caution, ⛔ stop") == "+ done, (!) caution, (x) stop"
    assert _pdf_safe("spread ≤ 15%, ≥ 3 comps, ≈ $400/sqft") == "spread <= 15%, >= 3 comps, ~ $400/sqft"
    assert _pdf_safe("rocket 🚀 emoji 😀 gone") == "rocket emoji gone"
    assert _pdf_safe("proceed 🚀.") == "proceed."
    # non-breaking hyphens and thin spaces become their plain twins, not dropped
    assert _pdf_safe("tier‑1 on 2025‑12‑28") == "tier-1 on 2025-12-28"
    assert _pdf_safe("third‑party comp‑engine") == "third-party comp-engine"
    assert _pdf_safe("1 000 km") == "1 000 km"
    # cp1252 typography survives untouched
    assert _pdf_safe("a — b · “quote” … en–dash $1,000") == "a — b · “quote” … en–dash $1,000"


def test_pdf_builds_with_unicode_heavy_narrative(subject):
    result, repo = _valuation(subject)
    narrative = ("## Reconciliation ✓\n"
                 "Estimate ≈ **$800,000** → range ≤ 5% ⚠️\n"
                 "- tier 1 → kept 🚀\n")
    pdf = build_pdf(subject, result, narrative, city_sales=repo.city_sales("Calgary"))
    assert pdf.startswith(b"%PDF")


def test_pdf_builds_for_insufficient_valuation(subject):
    repo = repo_of([make_sale("only")])
    result = run_valuation(subject, repo, as_of=TODAY)
    pdf = build_pdf(subject, result, narrative=None, city_sales=repo.city_sales("Calgary"))
    assert pdf.startswith(b"%PDF")
