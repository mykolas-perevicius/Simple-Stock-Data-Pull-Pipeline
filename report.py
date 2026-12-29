"""Build a portable page. All provider and input strings are escaped as text."""

import json
from collections import defaultdict
from datetime import date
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


def line(r, stamp):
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
    return f"""<tr><th scope="row">{escape(r.symbol)}<small>{escape(r.sector)}</small><small>{escape(r.industry)}</small><small class="warn">{quality(r, stamp)}</small></th>
    {cell("Revenue", money(r.revenue, r.currency), stmt + " " + escape(r.period))}
    {cell("Net income", money(r.net_income, r.currency), stmt)}
    {cell("Net margin", percent(r.net_margin), stmt)}
    {cell("Operating margin", percent(r.operating_margin), stmt)}
    {cell("Market value", money(r.market_cap, r.quote_currency), "Yahoo Finance · " + escape(r.quote_date or "—"))}
    {cell("FY growth", percent(r.growth), "Yahoo Finance<br>" + growth_date)}</tr>"""


def summary(stamp, records, previous):
    if previous is None:
        return "First snapshot. No earlier run to compare."
    then, _, before = previous
    common = records.keys() & before.keys()
    comparable = [
        (before[s], records[s])
        for s in common
        if currency(records[s].currency)
        and records[s].currency == before[s].currency
        and records[s].period in ("12M", "TTM")
        and records[s].period == before[s].period
    ]
    up = sum(b.revenue > a.revenue for a, b in comparable)
    down = sum(b.revenue < a.revenue for a, b in comparable)
    moves = []
    for s in sorted(common):
        a, b = before[s], records[s]
        if (
            a.market_cap
            and a.market_cap > 0
            and b.market_cap is not None
            and a.quote_date
            and b.quote_date > a.quote_date
            and currency(a.quote_currency)
            and a.quote_currency == b.quote_currency
        ):
            move = b.market_cap / a.market_cap - 1
            if move:
                moves.append((move, s, a.quote_date, b.quote_date))
    details = " ".join(
        f"{escape(s)} market value changed {move:+.2%} ({escape(left)} to {escape(right)})."
        for move, s, left, right in sorted(moves, key=lambda x: -abs(x[0]))[:2]
    )
    return (
        f"{details} Since {escape(then[:10])}, reported revenue rose for {up} companies, fell for {down} "
        f"and stayed the same for {len(comparable) - up}. "
        f"{len(common) - len(comparable)} were not comparable. "
        f"{len(records) - len(common)} newly available, {len(before) - len(common)} no longer present. "
        f"Yahoo Finance · {escape(stamp[:10])}."
    )


def quality(row, stamp, prices=None):
    flags = []
    as_of = date.fromisoformat(stamp[:10])
    if (as_of - date.fromisoformat(row.statement_date)).days > 450:
        flags.append("Late statement")
    if not currency(row.currency):
        flags.append("Unknown statement currency")
    if prices is None:
        prices = json.loads(row.prices).get("points", {})
    if not any(prices.values()):
        flags.append("Missing prices")
    elif not prices[max(prices)]:
        flags.append("Late prices")
    if any(prices.values()) and None in prices.values():
        flags.append(f"{sum(v is None for v in prices.values())} missing sessions")
    if not row.quote_date or not currency(row.quote_currency) or row.market_cap is None:
        flags.append("Incomplete quote")
    elif (prices and row.quote_date < max(prices)) or (
        not prices and (as_of - date.fromisoformat(row.quote_date)).days > 5
    ):
        flags.append("Late quote")
    if None in (row.net_income, row.net_margin, row.operating_margin, row.growth):
        flags.append("Missing financial data")
    return " · ".join(flags)


def compact(rows, stamp):
    """Share session dates and defer building table cells until they are visible."""
    calendars = {}
    closes = {}
    items = []
    details = {}
    for row in rows:
        data = json.loads(row.prices)
        points = data.get("points", {})
        days = tuple(sorted(points))
        calendar = calendars.setdefault(days, len(calendars))
        values = tuple(points[d] for d in days)
        price_index = closes.setdefault(values, len(closes))

        def money(value, code):
            return f"{amount(value)} {code or '—'}" if value is not None else "—"

        fields = (
            calendar,
            quality(row, stamp, points),
            row.sector,
            row.industry,
            (
                money(row.revenue, row.currency),
                money(row.net_income, row.currency),
                percent(row.net_margin),
                percent(row.operating_margin),
                money(row.market_cap, row.quote_currency),
                percent(row.growth),
            ),
            row.statement_date,
            row.period,
            row.quote_date,
            row.growth_start,
            row.growth_end,
            price_index,
            data.get("currency", row.quote_currency),
            data.get("calendar", ""),
        )
        items.append([row.symbol, details.setdefault(fields, len(details))])
    return json.dumps(
        {
            "dates": list(calendars),
            "closes": list(closes),
            "details": list(details),
            "items": items,
        },
        separators=(",", ":"),
    ).replace("<", r"\u003c")


def render(stamp, failed, records, previous=None, missing=()):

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
        rows="".join(line(r, stamp) for r in rows[:10]),
        summary=summary(stamp, records, previous),
        missing="".join(
            f"<p class='warn'>{escape(s)} · Missing · {escape(reason)}</p>"
            for s, reason in missing
        ),
        data=compact(rows, stamp),
        visit=Path(__file__).with_name("visit.js").read_text(encoding="utf-8"),
        compare=Path(__file__).with_name("compare.js").read_text(encoding="utf-8"),
    )
