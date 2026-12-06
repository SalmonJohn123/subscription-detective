"""
Geometry for the server-drawn SVG charts.

No chart library: Python works out where each bar goes, and the template
draws plain <svg> shapes. That keeps the page fast, works offline, and every
number is also shown in a table under the chart.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

# Size of the drawing (SVG units; it scales to the page width)
WIDTH, HEIGHT = 640, 240
LEFT, RIGHT, TOP, BOTTOM = 52, 12, 22, 28
MAX_BAR = 24          # bars are at most 24 units wide
CORNER = 4            # rounded top corners


@dataclass
class Bar:
    x: float
    y: float              # top of the bar
    width: float
    path: str             # "" when the value is 0 (nothing to draw)
    band_x: float         # the whole column slot: the hover / focus target
    band_width: float
    label: str            # e.g. "Dec 2026"
    tick: str             # short label under the axis, e.g. "Dec" or "Jan ’27"
    value: Decimal
    show_value: bool      # only the biggest bar gets a printed value
    over_budget: bool


def nice_step(maximum: float, target_ticks: int = 4) -> float:
    """A round tick step (1, 2 or 5 times a power of ten) giving about `target_ticks` gridlines."""
    if maximum <= 0:
        return 1
    rough = maximum / target_ticks
    power = 10 ** math.floor(math.log10(rough))
    for multiple in (1, 2, 5, 10):
        if rough <= multiple * power:
            return multiple * power
    return 10 * power


def _rounded_top_bar(x: float, y: float, width: float, baseline: float) -> str:
    """SVG path for a bar with 4-unit rounded top corners and a square bottom."""
    r = min(CORNER, baseline - y, width / 2)
    return (f"M{x:.1f},{baseline:.1f} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} "
            f"H{x + width - r:.1f} Q{x + width:.1f},{y:.1f} {x + width:.1f},{y + r:.1f} "
            f"V{baseline:.1f} Z")


def cash_flow_chart(points: list[tuple[date, Decimal]], budget: Decimal | None) -> dict:
    """Column chart of what is charged each month, with an optional budget line."""
    values = [float(v) for _, v in points]
    top_value = max(values + [float(budget or 0)])
    step = nice_step(top_value)
    y_max = step * max(1, math.ceil(top_value / step))
    if top_value >= y_max * 0.92:          # leave room above the tallest bar for its label
        y_max += step

    plot_w = WIDTH - LEFT - RIGHT
    plot_h = HEIGHT - TOP - BOTTOM
    baseline = TOP + plot_h

    def y_of(value: float) -> float:
        return baseline - value / y_max * plot_h

    band = plot_w / max(1, len(points))
    bar_w = min(MAX_BAR, band * 0.6)
    biggest = max(values) if values else 0

    bars = []
    for i, (month, value) in enumerate(points):
        band_x = LEFT + i * band
        x = band_x + (band - bar_w) / 2
        y = y_of(float(value))
        # show the year on the first month and on every January
        tick = f"{month:%b} ’{month:%y}" if i == 0 or month.month == 1 else f"{month:%b}"
        bars.append(Bar(
            x=x, y=y, width=bar_w, path=_rounded_top_bar(x, y, bar_w, baseline) if value > 0 else "",
            band_x=band_x, band_width=band, label=f"{month:%B %Y}", tick=tick, value=value,
            show_value=value > 0 and float(value) == biggest,
            over_budget=budget is not None and value > budget,
        ))
    # only label the first biggest bar if several tie
    seen = False
    for bar in bars:
        if bar.show_value:
            bar.show_value, seen = not seen, True

    grid = [{"y": y_of(v), "label": f"${v:,.0f}"}
            for v in (step * k for k in range(int(round(y_max / step)) + 1))]

    return {
        "width": WIDTH, "height": HEIGHT, "left": LEFT, "right": WIDTH - RIGHT, "baseline": baseline,
        "bars": bars, "grid": grid,
        "budget": None if budget is None else {"y": y_of(float(budget)), "amount": budget},
        "total": sum((v for _, v in points), Decimal(0)),
        "busiest": max(points, key=lambda p: p[1]) if points else None,
    }
