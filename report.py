"""Build a portable page. All provider and input strings are escaped as text."""

from collections import defaultdict
from html import escape
from pathlib import Path
from string import Template

from history import currency, percent

COLORS = ["#b6a1ff", "#60dec5", "#ffbc7b", "#7cbcff", "#fa91bd"]


def amount(value):
    if value is None:
        return "—"
    for unit, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= unit:
            return f"{value / unit:,.2f}{suffix}"
    return f"{value:,.2f}"


def dates(rows):
    ends = sorted({r.statement_date for r in rows})
    return escape(ends[0] if len(ends) == 1 else f"{ends[0]} to {ends[-1]}")


def sectors(code, rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r.sector].append(r)
    total = sum(r.revenue for r in rows)
    ordered = sorted(groups.items(), key=lambda pair: -sum(r.revenue for r in pair[1]))
    arcs, legend = [], []
    offset = 0
    positive = all(r.revenue >= 0 for r in rows) and total > 0
    for i, (sector, members) in enumerate(ordered):
        value = sum(r.revenue for r in members)
        color = COLORS[i % len(COLORS)]
        if positive:
            part = 100 * value / total
            arcs.append(
                f'<circle cx="60" cy="60" r="52" pathLength="100" stroke="{color}" stroke-dasharray="{max(0, part - 0.6)} 100" stroke-dashoffset="{-offset}"/>'
            )
            offset += part
        legend.append(
            f'<div class="key"><i style="background:{color}"></i><div>{escape(sector)}<small>Yahoo Finance · {dates(members)}</small></div><b>{amount(value)}</b></div>'
        )
    return f"""<section><h2>Revenue by sector <em>{code}</em></h2>
    <p>Latest statements · Yahoo Finance · {dates(rows)}</p>
    <div class="split"><div class="ring"><svg viewBox="0 0 120 120" aria-hidden="true">{"".join(arcs)}</svg>
    <div><strong>{amount(total)}</strong><small>{code} total</small></div></div>
    <div class="legend">{"".join(legend)}</div></div></section>"""


def growth(rows):
    ranked = sorted((r for r in rows if r.growth is not None), key=lambda r: -r.growth)[
        :5
    ]
    scale = max((abs(r.growth) for r in ranked), default=0) or 1
    bars = []
    for r in ranked:
        bars.append(f"""<div class="bar {"loss" if r.growth < 0 else ""}">
        <b>{escape(r.symbol)}</b><small>{escape(r.growth_start)} → {escape(r.growth_end)}</small>
        <div><i style="width:{100 * abs(r.growth) / scale:.3f}%"></i></div>
        <b>{r.growth:+.1%}</b></div>""")
    return f"""<section><h2>Revenue growth <em>YoY</em></h2>
    <p>Top five by fiscal year growth · Yahoo Finance</p>
    <div class="bars">{"".join(bars) or "No comparable fiscal years"}</div></section>"""


def line(r):
    stmt = f"Yahoo Finance · {escape(r.statement_date)}"

    def cell(label, value, source):
        return f'<td data-label="{label}">{value}<small>{source}</small></td>'

    def money(value, code):
        return f"{amount(value)} {escape(code or '—')}" if value is not None else "—"

    growth_date = (
        f"{escape(r.growth_start)} → {escape(r.growth_end)}"
        if r.growth is not None
        else "—"
    )
    return f"""<tr><th scope="row">{escape(r.symbol)}<small>{escape(r.sector)}</small><small>{escape(r.industry)}</small></th>
    {cell("Revenue", money(r.revenue, r.currency), stmt + " " + escape(r.period))}
    {cell("Net income", money(r.net_income, r.currency), stmt)}
    {cell("Net margin", percent(r.net_margin), stmt)}
    {cell("Operating margin", percent(r.operating_margin), stmt)}
    {cell("Market value", money(r.market_cap, r.quote_currency), "Yahoo Finance · " + escape(r.quote_date or "—"))}
    {cell("FY growth", percent(r.growth), "Yahoo Finance<br>" + growth_date)}</tr>"""


def render(stamp, failed, records):
    rows = list(records.values())
    groups = defaultdict(list)
    excluded = 0
    for r in rows:
        if currency(r.currency):
            groups[r.currency].append(r)
        else:
            excluded += 1
    charts = "".join(sectors(code, items) for code, items in sorted(groups.items()))
    template = Template(
        Path(__file__).with_name("report.html.in").read_text(encoding="utf-8")
    )
    return template.substitute(
        date=escape(stamp[:10]),
        charts=charts + growth(rows),
        failed=failed,
        excluded=excluded,
        count=len(rows),
        rows="".join(map(line, rows)),
    )
