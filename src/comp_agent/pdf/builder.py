"""Underwriter PDF report (ReportLab platypus).

Layout follows the shape of a standard appraisal report: title block with
file reference, executive summary, market conditions, value reconciliation,
analyst narrative, one section per comparable with its adjustment grid and
waterfall chart, then methodology, assumptions & limiting conditions, and a
certification/sign-off block. The executive summary, market commentary,
reconciliation and per-comp commentary are generated deterministically from
the engine's numbers, so the report reads as prose even in --no-llm mode.
"""

from __future__ import annotations

import hashlib
import html
import io
import re
from datetime import date

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import (
    HRFlowable,
    Image,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from comp_agent.pdf import charts
from comp_agent.schemas import (
    AdjustedComp,
    Confidence,
    MarketTrend,
    PropertyType,
    SaleRecord,
    SubjectProperty,
    ValuationResult,
)

NAVY = colors.HexColor("#16324f")
TEAL = colors.HexColor("#2a9d8f")
LIGHT = colors.HexColor("#f2f5f8")
GRID = colors.HexColor("#cdd6de")
MUTED = colors.HexColor("#5a6672")

_CONF_COLOR = {
    Confidence.HIGH: colors.HexColor("#2e7d32"),
    Confidence.MEDIUM: colors.HexColor("#b58900"),
    Confidence.LOW: colors.HexColor("#c0504d"),
    Confidence.INSUFFICIENT: colors.HexColor("#8b0000"),
}

_TYPE_LABEL = {
    PropertyType.DETACHED: "detached house",
    PropertyType.SEMI_DETACHED: "semi-detached house",
    PropertyType.TOWNHOUSE: "townhouse",
    PropertyType.APARTMENT: "apartment unit",
}

_styles = getSampleStyleSheet()
TITLE = ParagraphStyle("Title", parent=_styles["Heading1"], textColor=NAVY,
                       fontSize=22, leading=26, spaceAfter=0)
SUBTITLE = ParagraphStyle("Subtitle", parent=_styles["Normal"], textColor=TEAL,
                          fontSize=12, leading=15, spaceAfter=4)
H1 = ParagraphStyle("H1", parent=_styles["Heading1"], textColor=NAVY, fontSize=14,
                    spaceBefore=14, spaceAfter=4)
H2 = ParagraphStyle("H2", parent=_styles["Heading2"], textColor=NAVY, fontSize=11,
                    spaceBefore=10)
BODY = ParagraphStyle("Body", parent=_styles["BodyText"], fontSize=9, leading=13,
                      spaceAfter=4)
SMALL = ParagraphStyle("Small", parent=BODY, fontSize=7.5, textColor=MUTED)


def _money(v: int | None) -> str:
    return f"${v:,}" if v is not None else "—"


def _baths(v: float) -> str:
    return f"{v:g}"


# ReportLab's built-in Helvetica only covers WinAnsi (cp1252); anything outside
# it renders as a black box. LLM narratives freely use arrows, checkmarks, and
# emoji, so dynamic text is mapped to safe equivalents and the rest dropped.
_CHAR_FALLBACK = {
    "−": "-",            # minus sign
    "‐": "-",       # hyphen
    "‑": "-",       # non-breaking hyphen — LLMs use it in dates and "tier‑1"
    "‒": "-", "―": "-",  # figure dash, horizontal bar
    "→": "->", "←": "<-",
    "✓": "+", "✔": "+", "✅": "(+)",
    "⚠": "(!)", "⛔": "(x)", "❌": "(x)", "✖": "(x)",
    "≤": "<=", "≥": ">=", "≈": "~",
    "•": "•",  # bullet — in cp1252, keep explicit
    "️": "", "‍": "", "​": "",  # emoji variation/joiner/zero-width
}
# unicode space variants (thin, narrow no-break, figure…) -> plain space
_CHAR_FALLBACK.update({chr(c): " " for c in range(0x2000, 0x200B)})
_CHAR_FALLBACK[" "] = " "
_CHAR_FALLBACK["　"] = " "


def _pdf_safe(text: str) -> str:
    out = []
    for ch in text:
        if ch in _CHAR_FALLBACK:
            out.append(_CHAR_FALLBACK[ch])
            continue
        try:
            ch.encode("cp1252")
            out.append(ch)
        except UnicodeEncodeError:
            pass  # emoji and exotic glyphs Helvetica can't draw
    text = "".join(out)
    text = re.sub(r" {2,}", " ", text)      # gaps left by dropped glyphs
    return re.sub(r" +([.,;:!?])", r"\1", text)


def _md_inline(text: str) -> str:
    """Markdown bold/italics -> reportlab inline tags (everything else escaped)."""
    text = html.escape(_pdf_safe(text))
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"\*(.+?)\*", r"<i>\1</i>", text)
    return text


def _narrative_flowables(narrative: str) -> list:
    out = []
    for raw in narrative.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("## "):
            out.append(Paragraph(_md_inline(line[3:]), H2))
        elif line.startswith(("- ", "* ")):
            out.append(Paragraph(f"•&nbsp;&nbsp;{_md_inline(line[2:])}", BODY))
        else:
            out.append(Paragraph(_md_inline(line), BODY))
    return out


def _kv_table(rows: list[tuple[str, str]], col_widths=(1.7 * inch, 4.6 * inch)) -> Table:
    table = Table([[Paragraph(f"<b>{k}</b>", BODY), Paragraph(v, BODY)] for k, v in rows],
                  colWidths=col_widths)
    table.setStyle(TableStyle([
        ("ROWBACKGROUNDS", (0, 0), (-1, -1), [LIGHT, colors.white]),
        ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return table


def _img(png: bytes, width: float = 7.0 * inch) -> Image:
    img = Image(io.BytesIO(png))
    scale = width / img.imageWidth
    img.drawWidth = width
    img.drawHeight = img.imageHeight * scale
    return img


# ── generated commentary ────────────────────────────────────────────────────
# Deterministic prose derived from the engine's output. No LLM involved, so
# every report carries readable analysis even when the narrative is absent.

def _executive_summary(subject: SubjectProperty, result: ValuationResult) -> list[str]:
    extras = []
    if subject.garage_spaces:
        extras.append(f"{subject.garage_spaces} garage space"
                      + ("s" if subject.garage_spaces > 1 else ""))
    extras.append(("a finished" if subject.basement_finished else "an unfinished")
                  + " basement")
    p1 = (
        f"Valuance's automated comparable-sales model was engaged to estimate the "
        f"current market value of {subject.address}, {subject.city} — a "
        f"{subject.beds}-bedroom, {_baths(subject.baths)}-bathroom "
        f"{_TYPE_LABEL[subject.property_type]} of {subject.sqft:,} square feet in the "
        f"{subject.neighbourhood} neighbourhood, built in {subject.year_built}. "
        f"The property includes {' and '.join(extras)}."
    )

    if result.confidence == Confidence.INSUFFICIENT:
        p2 = (
            "After exhausting all three search tiers, the model was unable to "
            "assemble sufficient comparable-sale evidence to support a defensible "
            "value conclusion, and has therefore declined to issue an estimate. "
            "Per Valuance lending guidelines, a full third-party appraisal "
            "(AACI/CRA designated) is required before this file proceeds to a "
            "credit decision."
        )
    else:
        conf_clause = {
            Confidence.HIGH: ", reflecting strong comparable support and modest "
                             "adjustment levels",
            Confidence.MEDIUM: ", reflecting reasonable comparable support with "
                               "moderate adjustments",
            Confidence.LOW: "; per lending guidelines, senior underwriter sign-off "
                            "is required before any reliance is placed on it",
        }[result.confidence]
        p2 = (
            f"The model identified {len(result.comps)} comparable sales meeting the "
            f"tier-{result.tier_used} search criteria and adjusted each sale price "
            f"feature-by-feature to restate it as the subject. Reconciliation of the "
            f"adjusted prices indicates a market value of "
            f"{_money(result.point_estimate)}, within a supportable range of "
            f"{_money(result.range_low)} to {_money(result.range_high)}. Confidence "
            f"in this conclusion is rated {result.confidence.value.upper()}"
            f"{conf_clause}."
        )
    return [p1, p2]


def _market_commentary(trend: MarketTrend) -> str:
    direction = "appreciating" if trend.annual_pct >= 0 else "softening"
    text = (
        f"The {trend.city} market model is fitted on {trend.n_sales:,} sales from "
        f"the dataset and indicates prices {direction} at approximately "
        f"{abs(trend.annual_pct):.1%} per annum, with a median of "
        f"${trend.median_ppsf:,.0f} per square foot. Each comparable's sale price "
        f"is time-adjusted to the analysis date using this trend, so older sales "
        f"are restated in current dollars before feature adjustments are applied."
    )
    if not trend.reliable:
        text += (
            " Note: the underlying sample is below the reliability threshold, so "
            "the fitted trend should be treated as indicative only."
        )
    return text


def _reconciliation_commentary(result: ValuationResult) -> str:
    adjusted = [c.adjusted_price for c in result.comps]
    lo, hi = min(adjusted), max(adjusted)
    best_i, best = max(enumerate(result.comps, 1), key=lambda x: x[1].comp.similarity)
    mean_gross = sum(c.gross_adjustment_ratio for c in result.comps) / len(result.comps)

    spread = ""
    if result.point_estimate:
        spread = (f", a spread of {(hi - lo) / result.point_estimate:.0%} relative "
                  f"to the point estimate")
    if mean_gross < 0.15:
        gross_clause = ("indicating the comparables required only modest restatement "
                        "to reflect the subject")
    else:
        gross_clause = ("a material level of restatement — the conclusion should be "
                        "read alongside the flags in the executive summary")
    return (
        f"The {len(result.comps)} adjusted sale prices range from {_money(lo)} to "
        f"{_money(hi)}{spread}. The point estimate is the similarity-weighted mean "
        f"of these adjusted prices, so the greatest weight falls on Comparable "
        f"{best_i} ({best.comp.sale.address}, similarity "
        f"{best.comp.similarity:.2f}). Gross adjustments average "
        f"{mean_gross:.0%} of sale price across the set, {gross_clause}."
    )


def _comp_commentary(subject: SubjectProperty, comp: AdjustedComp) -> str:
    sale = comp.comp.sale
    diffs: list[str] = []
    d_sqft = sale.sqft - subject.sqft
    if abs(d_sqft) / subject.sqft >= 0.03:
        diffs.append(f"{abs(d_sqft):,} sq ft {'larger' if d_sqft > 0 else 'smaller'}")
    d_year = sale.year_built - subject.year_built
    if abs(d_year) >= 3:
        diffs.append(f"{abs(d_year)} years {'newer' if d_year > 0 else 'older'}")
    d_beds = sale.beds - subject.beds
    if d_beds:
        diffs.append(f"has {abs(d_beds)} {'more' if d_beds > 0 else 'fewer'} "
                     f"bedroom{'s' if abs(d_beds) > 1 else ''}")
    d_baths = sale.baths - subject.baths
    if abs(d_baths) >= 0.5:
        diffs.append(f"has {_baths(abs(d_baths))} {'more' if d_baths > 0 else 'fewer'} "
                     f"bathroom{'s' if abs(d_baths) > 1 else ''}")
    if sale.garage_spaces != subject.garage_spaces:
        diffs.append("offers more garage parking"
                     if sale.garage_spaces > subject.garage_spaces
                     else "offers less garage parking")
    if sale.basement_finished != subject.basement_finished:
        diffs.append("has a finished basement where the subject's is unfinished"
                     if sale.basement_finished
                     else "has an unfinished basement where the subject's is finished")

    if diffs:
        if len(diffs) == 1:
            compare = f"Relative to the subject it is {diffs[0]}"
        else:
            compare = (f"Relative to the subject it is "
                       f"{', '.join(diffs[:-1])}, and {diffs[-1]}")
        # smooth out "is has ..." when the first difference starts with a verb
        compare = compare.replace("it is has", "it has").replace("it is offers", "it offers")
    else:
        compare = "It is closely aligned with the subject across all key attributes"

    net = comp.adjusted_price - sale.sale_price
    return (
        f"This comparable sold for {_money(sale.sale_price)} on "
        f"{sale.sale_date.isoformat()}, {comp.comp.distance_km} km from the subject "
        f"in {sale.neighbourhood}. {compare}. Net adjustments of {net:+,} restate "
        f"the sale to {_money(comp.adjusted_price)}; gross adjustments total "
        f"{comp.gross_adjustment_ratio:.0%} of the sale price."
    )


_ASSUMPTIONS = [
    "Sale data is assumed accurate, complete, and to reflect arm's-length market "
    "transactions; individual sales were not independently verified.",
    "No physical inspection of the subject property or the comparables was "
    "performed. Condition is assumed average for age, and the subject attributes "
    "supplied to the model are assumed correct.",
    "The value conclusion applies as at the report date only and is sensitive to "
    "market movement after that date.",
    "This report is the output of an automated decision-support tool. It is not an "
    "appraisal under Appraisal Institute of Canada (AIC) standards and must not be "
    "represented as one where policy or regulation requires an appraisal.",
    "Use of this report is restricted to Valuance internal underwriting. No "
    "third party may rely on its contents for any purpose.",
]


# ── page chrome ──────────────────────────────────────────────────────────────

def _make_canvas(header_right: str):
    """Canvas that buffers pages so the footer can show 'Page X of Y'."""

    class NumberedCanvas(pdfcanvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._saved_pages: list[dict] = []

        def showPage(self):
            self._saved_pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._saved_pages)
            for state in self._saved_pages:
                self.__dict__.update(state)
                self._draw_chrome(total)
                super().showPage()
            super().save()

        def _draw_chrome(self, total: int):
            w, h = letter
            self.setStrokeColor(GRID)
            self.setLineWidth(0.5)
            self.setFont("Helvetica", 7)
            self.setFillColor(MUTED)
            # footer on every page
            self.line(0.7 * inch, 0.55 * inch, w - 0.7 * inch, 0.55 * inch)
            self.drawString(
                0.7 * inch, 0.42 * inch,
                "Valuance — Confidential · Automated decision-support output · "
                "Internal underwriting use only")
            self.drawRightString(w - 0.7 * inch, 0.42 * inch,
                                 f"Page {self._pageNumber} of {total}")
            # running header from page 2 onward
            if self._pageNumber > 1:
                self.drawString(0.7 * inch, h - 0.5 * inch,
                                "VALUANCE — COMPARABLE SALES ANALYSIS")
                self.drawRightString(w - 0.7 * inch, h - 0.5 * inch, header_right)
                self.line(0.7 * inch, h - 0.56 * inch, w - 0.7 * inch, h - 0.56 * inch)

    return NumberedCanvas


# ── document ─────────────────────────────────────────────────────────────────

def build_pdf(
    subject: SubjectProperty,
    result: ValuationResult,
    narrative: str | None = None,
    city_sales: list[SaleRecord] | None = None,
) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=letter,
        leftMargin=0.7 * inch, rightMargin=0.7 * inch,
        topMargin=0.8 * inch, bottomMargin=0.8 * inch,
        title=f"Comp Analysis — {subject.address}",
        author="Valuance comp-agent",
    )
    story = []
    today = date.today()
    file_ref = ("VAL-AVM-" + today.strftime("%Y%m%d") + "-"
                + hashlib.sha1(f"{subject.address}|{subject.city}".encode()).hexdigest()[:6].upper())
    section = 0

    def heading(text: str) -> Paragraph:
        nonlocal section
        section += 1
        return Paragraph(f"{section}.&nbsp;&nbsp;{text}", H1)

    # --- Title block ---------------------------------------------------------
    story.append(Paragraph("VALUANCE", TITLE))
    story.append(Paragraph("Comparable Sales Analysis Report", SUBTITLE))
    story.append(HRFlowable(width="100%", thickness=2, color=TEAL, spaceAfter=10))
    story.append(_kv_table([
        ("File reference", file_ref),
        ("Subject property", f"{subject.address}, {subject.city} — {subject.neighbourhood}"),
        ("Report / effective date", today.isoformat()),
        ("Prepared by", "Valuance comp-agent v0.1 (automated valuation model)"),
        ("Intended use", "Internal underwriting decision support — Valuance only"),
    ]))

    # --- 1. Executive summary --------------------------------------------------
    story.append(heading("Executive Summary"))
    for para in _executive_summary(subject, result):
        story.append(Paragraph(para, BODY))
    story.append(Spacer(1, 6))

    conf_color = _CONF_COLOR[result.confidence]
    summary = Table(
        [[
            Paragraph(f"<b>Estimated value</b><br/><font size=14>{_money(result.point_estimate)}</font>", BODY),
            Paragraph(f"<b>Range</b><br/>{_money(result.range_low)} – {_money(result.range_high)}", BODY),
            Paragraph(
                f"<b>Confidence</b><br/><font color='{conf_color.hexval()}'>"
                f"<b>{result.confidence.value.upper()}</b></font>", BODY),
            Paragraph(f"<b>Comps / tier</b><br/>{len(result.comps)} comps · tier {result.tier_used} of 3", BODY),
        ]],
        colWidths=[1.85 * inch] * 4,
    )
    summary.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, NAVY),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, GRID),
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(summary)

    # Escalation box — mirrors the web UI banner so no surface understates it.
    if result.confidence in (Confidence.LOW, Confidence.INSUFFICIENT):
        if result.confidence == Confidence.INSUFFICIENT:
            color, bg = _CONF_COLOR[Confidence.INSUFFICIENT], colors.HexColor("#fdecea")
            text = (
                "MANUAL REVIEW REQUIRED — NO AUTOMATED VALUE ISSUED. Insufficient "
                "comparable support; per lending guidelines this output must not be "
                "used for a credit decision. Order a full third-party appraisal "
                "(AACI/CRA designated)."
            )
        else:
            color, bg = _CONF_COLOR[Confidence.LOW], colors.HexColor("#fdf6e3")
            text = (
                "LOW CONFIDENCE — SENIOR UNDERWRITER SIGN-OFF REQUIRED. Comp support "
                "is thin, widely spread, or heavily adjusted; per lending guidelines "
                "treat this range as supporting evidence only."
            )
        box = Table([[Paragraph(f"<b>{text}</b>", BODY)]], colWidths=[7.1 * inch])
        box.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 1.2, color),
            ("BACKGROUND", (0, 0), (-1, -1), bg),
            ("TOPPADDING", (0, 0), (-1, -1), 8),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ]))
        story.append(Spacer(1, 8))
        story.append(box)

    if result.flags:
        story.append(Paragraph("Flags", H2))
        icons = {"info": "•", "warning": "(!)", "critical": "(x)"}
        for f in result.flags:
            story.append(Paragraph(
                f"{icons[f.severity.value]} <b>{html.escape(f.code)}</b> — "
                f"{html.escape(_pdf_safe(f.message))}", BODY))

    # --- 2. Subject property ----------------------------------------------------
    story.append(heading("Subject Property"))
    story.append(_kv_table([
        ("Address", f"{subject.address}, {subject.city}"),
        ("Neighbourhood", subject.neighbourhood),
        ("Type", _TYPE_LABEL[subject.property_type]),
        ("Size", f"{subject.sqft:,} sqft · {subject.beds} bed / {_baths(subject.baths)} bath"),
        ("Year built", str(subject.year_built)),
        ("Garage / basement",
         f"{subject.garage_spaces} space(s) / "
         f"{'finished' if subject.basement_finished else 'unfinished'} basement"),
    ]))

    # --- 3. Market conditions ---------------------------------------------------
    if result.market_trend:
        story.append(heading("Market Conditions"))
        story.append(Paragraph(_market_commentary(result.market_trend), BODY))
        if city_sales:
            story.append(_img(charts.market_trend_chart(city_sales, result.market_trend)))

    # --- 4. Value reconciliation --------------------------------------------------
    if result.comps:
        story.append(heading("Value Reconciliation"))
        story.append(Paragraph(_reconciliation_commentary(result), BODY))
        story.append(_img(charts.price_comparison_chart(result)))
        story.append(_img(charts.similarity_chart(result)))

    # --- 5. Analyst narrative ----------------------------------------------------
    if narrative:
        story.append(PageBreak())
        story.append(heading("Analyst Narrative"))
        story.append(HRFlowable(width="100%", color=GRID))
        story.extend(_narrative_flowables(narrative))

    # --- 6. Comparables, one section per page --------------------------------------
    if result.comps:
        story.append(PageBreak())
        story.append(heading("Comparable Sales & Adjustments"))
        story.append(Paragraph(
            "Each comparable below is presented with its attributes, a commentary on "
            "how it differs from the subject, and the full adjustment grid restating "
            "its sale price as the subject property.", BODY))
        for i, comp in enumerate(result.comps, 1):
            sale = comp.comp.sale
            if i > 1:
                story.append(PageBreak())
            story.append(Paragraph(f"{section}.{i}&nbsp;&nbsp;Comparable {i} — {sale.address}", H2))
            story.append(_kv_table([
                ("Sold", f"{_money(sale.sale_price)} on {sale.sale_date.isoformat()}"),
                ("Location", f"{sale.neighbourhood} · {comp.comp.distance_km} km from subject"),
                ("Attributes",
                 f"{sale.sqft:,} sqft · {sale.beds} bed / {_baths(sale.baths)} bath · "
                 f"built {sale.year_built} · {sale.garage_spaces} garage · "
                 f"{'finished' if sale.basement_finished else 'unfinished'} basement"),
                ("Similarity", f"{comp.comp.similarity:.2f}"),
            ]))
            story.append(Spacer(1, 6))
            story.append(Paragraph(_comp_commentary(subject, comp), BODY))
            story.append(Spacer(1, 4))

            if comp.adjustments:
                adj_rows = [["Adjustment", "Amount", "Rationale"]] + [
                    [a.feature, f"{a.amount:+,}", Paragraph(html.escape(_pdf_safe(a.rationale)), BODY)]
                    for a in comp.adjustments
                ] + [["Adjusted price", _money(comp.adjusted_price),
                      f"gross adjustment {comp.gross_adjustment_ratio:.0%}"]]
                adj = Table(adj_rows, colWidths=[1.3 * inch, 1.1 * inch, 3.9 * inch])
                adj.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("GRID", (0, 0), (-1, -1), 0.4, GRID),
                    ("BACKGROUND", (0, -1), (-1, -1), LIGHT),
                    ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                    ("ALIGN", (1, 1), (1, -1), "RIGHT"),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]))
                story.append(adj)
                story.append(Spacer(1, 10))
                story.append(_img(charts.adjustment_waterfall(comp)))
            else:
                story.append(Paragraph("No adjustments required — directly comparable.", BODY))

            for f in comp.flags:
                story.append(Paragraph(f"(!) {html.escape(_pdf_safe(f.message))}", BODY))

    # --- 7. Methodology & scope of work ---------------------------------------------
    story.append(PageBreak())
    story.append(heading("Methodology & Scope of Work"))
    story.append(Paragraph(
        "Comparables are selected by hard filters (same city and property type; "
        "distance, recency and size limits per search tier) and ranked by a "
        "weighted similarity score across location, recency, size, age and "
        "amenities. Each comparable's sale price is adjusted feature-by-feature "
        "to restate it as the subject, including a market-time adjustment from a "
        "trend fitted to the sales dataset. The point estimate is the "
        "similarity-weighted mean of the adjusted prices; the range reflects "
        "their spread. Comparables whose gross adjustments exceed policy limits "
        "are flagged, and the model withholds a value entirely when comparable "
        "support is insufficient. Adjustment values and thresholds are maintained "
        "in configuration and reviewed by the lending team.", BODY))
    story.append(Paragraph(
        "The scope of this engagement is limited to a desktop analysis of recorded "
        "sale transactions. It does not include a site visit, title review, "
        "environmental assessment, or verification of legal or zoning status.", BODY))

    # --- 8. Assumptions & limiting conditions ---------------------------------------
    story.append(heading("Assumptions & Limiting Conditions"))
    for i, item in enumerate(_ASSUMPTIONS, 1):
        story.append(Paragraph(f"{i}. {item}", BODY))

    # --- 9. Certification & sign-off -------------------------------------------------
    story.append(heading("Certification & Sign-off"))
    story.append(Paragraph(
        "This report was generated by Valuance's automated comparable-sales "
        "model (comp-agent v0.1). The figures presented are computed "
        "deterministically from the sales dataset and the configuration in force "
        "at the report date; the analyst narrative, where present, is "
        "AI-generated and grounded in the same figures.", BODY))
    story.append(Spacer(1, 18))
    signoff = Table(
        [["Reviewed by (underwriter)", "Title", "Date"],
         ["", "", ""]],
        colWidths=[3.2 * inch, 2.2 * inch, 1.7 * inch],
        rowHeights=[None, 32],
    )
    signoff.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("TEXTCOLOR", (0, 0), (-1, 0), MUTED),
        ("LINEBELOW", (0, 1), (-1, 1), 0.8, NAVY),
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
    ]))
    story.append(signoff)
    story.append(Spacer(1, 10))
    story.append(Paragraph(
        "DISCLAIMER: This document is produced by an automated decision-support "
        "tool for internal underwriting use by Valuance. It is not an appraisal "
        "and does not replace one where policy or regulation requires it.", SMALL))

    doc.build(story, canvasmaker=_make_canvas(f"{subject.address}, {subject.city}"))
    return buf.getvalue()
