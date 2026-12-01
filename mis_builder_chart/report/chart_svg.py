# Copyright 2026 KMEE
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
"""Draw the chart data as SVG for the PDF export, since wkhtmltopdf cannot run
Chart.js. The colors are the ones of the Odoo graph view."""

import math

from markupsafe import Markup, escape

COLORS = ["#4EA7F2", "#EA6175", "#43C5B1", "#F4A261", "#8481DD", "#FFD86D"]
WIDTH, HEIGHT = 1000, 340
LEFT, RIGHT, TOP, BOTTOM = 80, 20, 40, 30


def _color(index):
    return COLORS[index % len(COLORS)]


def _legend(labels):
    parts, x = [], LEFT
    for index, label in enumerate(labels):
        parts.append(
            f'<rect x="{x}" y="8" width="14" height="10" fill="{_color(index)}"/>'
            f'<text x="{x + 18}" y="17" font-size="12">{escape(label)}</text>'
        )
        x += 32 + 7 * len(label)
    return parts


def _nice_step(span):
    raw = (span or 1) / 5
    magnitude = 10 ** math.floor(math.log10(raw))
    return next(f * magnitude for f in (1, 2, 2.5, 5, 10) if raw <= f * magnitude)


def _axes_chart(chart):
    labels, datasets = chart["labels"], chart["datasets"]
    values = [v for dataset in datasets for v in dataset["data"] if v is not None]
    step = _nice_step(max(values + [0]) - min(values + [0]))
    low = math.floor(min(values + [0]) / step) * step
    high = math.ceil(max(values + [0]) / step) * step or step
    plot_height = HEIGHT - TOP - BOTTOM
    band = (WIDTH - LEFT - RIGHT) / max(len(labels), 1)

    def y(value):
        return TOP + (high - value) / (high - low) * plot_height

    parts = []
    for i in range(round((high - low) / step) + 1):
        tick = low + i * step
        parts.append(
            f'<line x1="{LEFT}" y1="{y(tick):.1f}" x2="{WIDTH - RIGHT}" '
            f'y2="{y(tick):.1f}" stroke="{"#999" if tick == 0 else "#e5e5e5"}"/>'
            f'<text x="{LEFT - 6}" y="{y(tick) + 4:.1f}" font-size="11" '
            f'text-anchor="end">{tick:,.0f}</text>'
        )
    bars = [
        (index, dataset)
        for index, dataset in enumerate(datasets)
        if dataset.get("type", chart["type"]) == "bar"
    ]
    bar_width = band * 0.8 / max(len(bars), 1)
    for pos, label in enumerate(labels):
        x = LEFT + pos * band
        parts.append(
            f'<text x="{x + band / 2:.1f}" y="{HEIGHT - 10}" font-size="11" '
            f'text-anchor="middle">{escape(label)}</text>'
        )
        for slot, (index, dataset) in enumerate(bars):
            value = dataset["data"][pos]
            if value is not None:
                top, bottom = sorted((y(value), y(0)))
                parts.append(
                    f'<rect x="{x + band * 0.1 + slot * bar_width:.1f}" '
                    f'y="{top:.1f}" width="{bar_width:.1f}" '
                    f'height="{bottom - top:.1f}" fill="{_color(index)}"/>'
                )
    for index, dataset in enumerate(datasets):
        if dataset.get("type", chart["type"]) != "line":
            continue
        points = [
            (LEFT + (pos + 0.5) * band, y(value))
            for pos, value in enumerate(dataset["data"])
            if value is not None
        ]
        coords = " ".join(f"{px:.1f},{py:.1f}" for px, py in points)
        parts.append(
            f'<polyline points="{coords}" fill="none" '
            f'stroke="{_color(index)}" stroke-width="2"/>'
        )
        parts += [
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3" fill="{_color(index)}"/>'
            for px, py in points
        ]
    return parts + _legend([dataset["label"] for dataset in datasets])


def _pie_chart(chart):
    values = chart["datasets"][0]["data"] if chart["datasets"] else []
    slices = [
        (index, value) for index, value in enumerate(values) if value and value > 0
    ]
    total = sum(value for __, value in slices)
    cx, cy, radius = WIDTH / 2, (TOP + HEIGHT) / 2, (HEIGHT - TOP) / 2 - 10
    parts, angle = [], -math.pi / 2
    for index, value in slices:
        sweep = 2 * math.pi * value / total
        if len(slices) == 1:
            parts.append(
                f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="{_color(index)}"/>'
            )
            break
        x1, y1 = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
        angle += sweep
        x2, y2 = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
        parts.append(
            f'<path d="M{cx},{cy} L{x1:.1f},{y1:.1f} A{radius},{radius} 0 '
            f'{int(sweep > math.pi)} 1 {x2:.1f},{y2:.1f} Z" '
            f'fill="{_color(index)}" stroke="#fff"/>'
        )
    return parts + _legend(chart["labels"])


def chart_to_svg(chart):
    parts = _pie_chart(chart) if chart["type"] == "pie" else _axes_chart(chart)
    return Markup(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="sans-serif" fill="#333">'
        f'{"".join(parts)}</svg>'
    )
