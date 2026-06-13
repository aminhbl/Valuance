"""Chart rendering for the underwriter PDF (matplotlib, Agg backend).

Each function returns PNG bytes ready to embed in the report. Charts use a
restrained palette and label everything — these pages go in a credit file,
not a pitch deck.
"""

from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

from comp_agent.schemas import AdjustedComp, MarketTrend, SaleRecord, ValuationResult  # noqa: E402

NAVY = "#16324f"
TEAL = "#2a9d8f"
AMBER = "#e9a23b"
RED = "#c0504d"
GRAY = "#9aa5b1"

_money_fmt = FuncFormatter(lambda v, _: f"${v:,.0f}")


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def price_comparison_chart(result: ValuationResult) -> bytes:
    """Sale vs adjusted price per comp, with the estimate and range band."""
    comps = result.comps
    labels = [c.comp.sale.id for c in comps]
    x = range(len(comps))
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    ax.bar([i - 0.2 for i in x], [c.comp.sale.sale_price for c in comps],
           width=0.4, color=GRAY, label="Sale price")
    ax.bar([i + 0.2 for i in x], [c.adjusted_price for c in comps],
           width=0.4, color=TEAL, label="Adjusted price")
    if result.point_estimate:
        ax.axhspan(result.range_low, result.range_high, color=NAVY, alpha=0.08,
                   label="Value range")
        ax.axhline(result.point_estimate, color=NAVY, linewidth=1.4,
                   linestyle="--", label="Estimate")
    ax.set_xticks(list(x), labels, fontsize=8)
    ax.yaxis.set_major_formatter(_money_fmt)
    ax.tick_params(axis="y", labelsize=8)
    ax.legend(fontsize=8, ncols=4, loc="lower right")
    ax.set_title("Comparable sale prices vs adjusted prices", fontsize=10, color=NAVY)
    ax.spines[["top", "right"]].set_visible(False)
    return _png(fig)


def market_trend_chart(city_sales: list[SaleRecord], trend: MarketTrend) -> bytes:
    """$/sqft scatter over time with the fitted trend line."""
    sales = sorted(city_sales, key=lambda s: s.sale_date)
    step = max(1, len(sales) // 600)  # keep the scatter readable
    sales = sales[::step]
    dates = [s.sale_date for s in sales]
    ppsf = [s.sale_price / s.sqft for s in sales]

    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    ax.scatter(dates, ppsf, s=6, color=GRAY, alpha=0.45, linewidths=0)
    if trend.reliable and dates:
        origin = min(dates)
        daily = trend.annual_pct / 365.0 * trend.median_ppsf
        # Anchor the fitted line at the median midway through the window.
        mid = (max(dates) - origin).days / 2
        ys = [trend.median_ppsf + daily * ((d - origin).days - mid) for d in dates]
        ax.plot(dates, ys, color=NAVY, linewidth=1.6,
                label=f"Fitted trend {trend.annual_pct:+.1%}/yr")
        ax.legend(fontsize=8)
    ax.yaxis.set_major_formatter(_money_fmt)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
    ax.tick_params(labelsize=8)
    ax.set_title(f"{trend.city} price per sqft — {trend.n_sales} sales", fontsize=10, color=NAVY)
    ax.spines[["top", "right"]].set_visible(False)
    return _png(fig)


def similarity_chart(result: ValuationResult) -> bytes:
    """Horizontal similarity bars — how much weight each comp carries."""
    comps = list(reversed(result.comps))
    labels = [f"{c.comp.sale.id}  ({c.comp.distance_km} km)" for c in comps]
    fig, ax = plt.subplots(figsize=(7.2, 0.42 * len(comps) + 0.9))
    ax.barh(labels, [c.comp.similarity for c in comps], color=NAVY, height=0.55)
    ax.set_xlim(0, 1)
    ax.tick_params(labelsize=8)
    ax.set_title("Similarity to subject (reconciliation weight)", fontsize=10, color=NAVY)
    ax.spines[["top", "right"]].set_visible(False)
    return _png(fig)


def adjustment_waterfall(comp: AdjustedComp) -> bytes:
    """Waterfall: comp sale price -> each adjustment -> adjusted price."""
    sale = comp.comp.sale
    steps = [("Sale price", sale.sale_price)] + [
        (a.feature, a.amount) for a in comp.adjustments
    ] + [("Adjusted", comp.adjusted_price)]

    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    running = 0
    for i, (label, amount) in enumerate(steps):
        first, last = i == 0, i == len(steps) - 1
        if first or last:
            ax.bar(i, amount, color=NAVY if last else GRAY)
            running = amount if first else running
            ax.annotate(f"${amount:,.0f}", (i, amount), ha="center", va="bottom", fontsize=7)
        else:
            color = TEAL if amount >= 0 else RED
            ax.bar(i, amount, bottom=running, color=color)
            ax.annotate(f"{amount:+,.0f}", (i, running + max(amount, 0)),
                        ha="center", va="bottom", fontsize=7)
            running += amount
    ax.set_xticks(range(len(steps)), [s[0] for s in steps], fontsize=7, rotation=20)
    ax.yaxis.set_major_formatter(_money_fmt)
    ax.tick_params(axis="y", labelsize=8)
    lo = min(sale.sale_price, comp.adjusted_price)
    ax.set_ylim(lo * 0.9, max(sale.sale_price, comp.adjusted_price) * 1.06)
    ax.set_title(f"Adjustments — {sale.id} ({sale.address})", fontsize=10, color=NAVY)
    ax.spines[["top", "right"]].set_visible(False)
    return _png(fig)
