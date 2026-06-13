"""Generate the sample PDF documents in knowledge/.

The RAG corpus mixes markdown notes with PDFs because that is what a real
lending knowledge base looks like — appraisal excerpts and policy bulletins
arrive as PDFs. Re-run after editing the content below:

    python scripts/generate_knowledge_pdfs.py
"""

from __future__ import annotations

from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

KNOWLEDGE = Path(__file__).resolve().parents[1] / "knowledge"

_styles = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=_styles["Heading1"], fontSize=14)
H2 = ParagraphStyle("H2", parent=_styles["Heading2"], fontSize=11)
BODY = ParagraphStyle("Body", parent=_styles["BodyText"], fontSize=9.5, leading=13)

DOCS: dict[str, list[tuple[str, str]]] = {
    # (style, text) pairs; "appraisal excerpt" supports rural/acreage files
    "appraisal-excerpt-rocky-view-acreage.pdf": [
        ("h1", "Appraisal Report Excerpt — Acreage Residential, Rocky View County"),
        ("body", "Excerpt from a full narrative appraisal (AACI designated) retained "
                 "for an acreage residential file, reproduced for underwriting "
                 "reference. Identifying details removed. (Synthetic sample.)"),
        ("h2", "Market Overview and Exposure Time"),
        ("body", "The acreage market on the Calgary fringe is thin and seasonal. "
                 "Typical exposure time for acreage residential product in Rocky View "
                 "County is 60 to 120 days, roughly double the urban detached norm. "
                 "Sales volumes are concentrated in spring; winter sales frequently "
                 "reflect motivated vendors and should be weighted accordingly. The "
                 "appraiser cautions that automated estimates calibrated on urban "
                 "volume will overstate confidence in this market segment."),
        ("h2", "Comparable Selection in Thin Markets"),
        ("body", "Where fewer than three closed sales exist within 10 km and 12 "
                 "months, the appraiser expands first by time (to 18 months, with "
                 "market-conditions adjustment) before expanding by distance, since "
                 "acreage value drivers (parcel size, services, outbuildings) vary "
                 "sharply across districts. Gross adjustments above 25% on any "
                 "comparable indicate the comparable should be replaced rather than "
                 "further adjusted."),
        ("h2", "Site and Services Adjustments"),
        ("body", "Well and septic condition dominate acreage adjustments: a "
                 "non-compliant septic field typically commands a $25,000–$40,000 "
                 "price concession in this market. Heated shops and outbuildings "
                 "return roughly 40–60 cents on the replacement dollar. Parcel size "
                 "contributes little marginal value above 4 acres for residential "
                 "buyers; valuing additional acres at full per-acre rates overstates "
                 "value."),
    ],
    "policy-bulletin-2026-01-avm-use.pdf": [
        ("h1", "Underwriting Policy Bulletin 2026-01 — Use of Automated Valuations"),
        ("body", "Effective 2026-02-01. Applies to all residential credit files. "
                 "Supersedes bulletin 2024-07. (Synthetic sample.)"),
        ("h2", "Permitted Use by Confidence Grade"),
        ("body", "HIGH confidence: automated value may stand alone for loans up to "
                 "$1.5M and LTV up to 75%. MEDIUM: automated value stands alone up "
                 "to 70% LTV; above that, a drive-by review is required. LOW: the "
                 "automated range is supporting evidence only and requires senior "
                 "underwriter sign-off; it must not be the sole basis of value. "
                 "INSUFFICIENT: order a full appraisal — the file must not proceed "
                 "on the automated output."),
        ("h2", "Rural, Acreage and Unique Properties"),
        ("body", "All rural and acreage residential files require a full third-party "
                 "appraisal regardless of confidence grade. Maximum LTV on rural "
                 "residential is 65%. Treat automated comp output as a ceiling check "
                 "against the appraisal, not as a midpoint."),
        ("h2", "Condominium Files"),
        ("body", "Where a special assessment is disclosed or reserve-fund study is "
                 "older than five years, deduct the assessed amount from value and "
                 "apply a 5% LTV haircut. Downtown Edmonton apartment product "
                 "currently carries an inventory warning: apply the LOW-confidence "
                 "handling rules to any automated valuation in postal zones T5J and "
                 "T5K until further notice."),
    ],
    "market-outlook-2026-q2.pdf": [
        ("h1", "Alberta Residential Market Outlook — Q2 2026"),
        ("body", "Quarterly research note for underwriting staff. Data to 2026-05-31. "
                 "(Synthetic sample.)"),
        ("h2", "Calgary"),
        ("body", "Detached prices continue to appreciate at 5–7% annualized with "
                 "inventory near historic lows in the inner-ring suburbs. Bidding "
                 "premiums above list are common below $900K; comparables older than "
                 "90 days materially understate current value without a market-time "
                 "adjustment. The acreage fringe (Rocky View, Foothills) remains thin "
                 "— see the standing guidance on rural files."),
        ("h2", "Edmonton"),
        ("body", "The detached market is balanced, appreciating 3–4% annualized. The "
                 "downtown condominium segment remains oversupplied: days-on-market "
                 "averages 74, assignment sales are discounting 8–12% below "
                 "developer list, and several buildings carry disclosed special "
                 "assessments. Underwriters should expect adjusted comparable values "
                 "in this segment to cluster wide and confidence grades to come in "
                 "LOW more often than the city-wide average."),
        ("h2", "Rate Environment"),
        ("body", "With the overnight rate easing cycle complete, affordability is "
                 "improving slowly; no near-term shock is anticipated, but stress "
                 "test renewals originated at 2021–2022 lows continue through 2027 "
                 "and remain the principal forward risk to collateral values."),
    ],
}


def main() -> None:
    KNOWLEDGE.mkdir(exist_ok=True)
    for filename, blocks in DOCS.items():
        path = KNOWLEDGE / filename
        doc = SimpleDocTemplate(
            str(path), pagesize=letter,
            leftMargin=0.9 * inch, rightMargin=0.9 * inch,
            topMargin=0.9 * inch, bottomMargin=0.9 * inch,
        )
        story = []
        for kind, text in blocks:
            style = {"h1": H1, "h2": H2, "body": BODY}[kind]
            story.append(Paragraph(text, style))
            story.append(Spacer(1, 4))
        doc.build(story)
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
