"""Draw HEATMAP results in the terminal.

Honeycomb returns, for every time slice in ``data.series``, a histogram under the key
``HEATMAP(<column>)``: ``{"base_value", "step_size", "counts", "min_value", "max_value"}``.
Bucket ``i`` covers ``[base_value + i*step_size, base_value + (i+1)*step_size)``.
"""

from __future__ import annotations

import math
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta

from .parser import NO_TABLE_OPS, Query

SHADES = " ░▒▓█"
# 256-colour ramp, dark blue -> cyan -> green -> yellow -> red
RAMP = [17, 19, 25, 31, 37, 43, 41, 77, 113, 149, 185, 221, 214, 208, 202, 196]
MAX_ROWS = 18


@dataclass
class Grid:
    cells: list[list[int]]  # [row][col], row 0 = highest values
    row_floors: list[float]  # lower edge of each row's value range
    row_step: float  # value range covered by one row
    start: datetime
    end: datetime
    events: int


def build_grid(points: list[tuple[datetime, dict]], max_cols: int, max_rows: int = MAX_ROWS) -> Grid | None:
    """Bin (time, histogram) slices into a rows x cols count matrix."""
    points = sorted((p for p in points if any(p[1].get("counts", []))), key=lambda p: p[0])
    if not points:
        return None
    # value extent covered by non-empty buckets
    buckets = [
        (h["base_value"] + i * h["step_size"], h["step_size"], c)
        for _, h in points
        for i, c in enumerate(h["counts"])
        if c
    ]
    lo = min(b[0] for b in buckets)
    hi = max(b[0] + b[1] for b in buckets)
    step = min(b[1] for b in buckets)
    nrows = max(1, min(max_rows, round((hi - lo) / step)))
    row_step = (hi - lo) / nrows
    # time extent: slices are evenly spaced, so use the smallest gap as the slice width
    times = [p[0] for p in points]
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:]) if b > a]
    width = min(gaps) if gaps else 1.0
    t0 = times[0]
    span = (times[-1] - t0).total_seconds() + width
    ncols = max(1, min(max_cols, round(span / width)))
    cells = [[0] * ncols for _ in range(nrows)]
    for t, h in points:
        col = min(ncols - 1, int((t - t0).total_seconds() / span * ncols))
        for i, c in enumerate(h["counts"]):
            if c:
                mid = h["base_value"] + (i + 0.5) * h["step_size"]
                row = min(nrows - 1, int((mid - lo) / row_step))
                cells[nrows - 1 - row][col] += c
    floors = [lo + (nrows - 1 - r) * row_step for r in range(nrows)]
    return Grid(cells, floors, row_step, t0, t0 + timedelta(seconds=span), sum(map(sum, cells)))


def _si(v: float) -> str:
    for limit, suffix in ((1e9, "G"), (1e6, "M"), (1e3, "k")):
        if abs(v) >= limit:
            return f"{v / limit:.3g}{suffix}"
    return f"{v:.3g}"


def _shade(count: int, peak: int, color: bool) -> str:
    if count <= 0:
        return " "
    frac = math.log1p(count) / math.log1p(peak)  # log scale: a few huge cells don't wash out the rest
    if color:
        return f"\x1b[48;5;{RAMP[min(len(RAMP) - 1, int(frac * len(RAMP)))]}m \x1b[0m"
    return SHADES[max(1, min(len(SHADES) - 1, math.ceil(frac * (len(SHADES) - 1))))]


def render_grid(grid: Grid, title: str, color: bool = False) -> str:
    peak = max(max(r) for r in grid.cells)
    labels = [_si(f) for f in grid.row_floors]
    lw = max(len(s) for s in labels)
    ncols = len(grid.cells[0])
    lines = [title]
    for label, row in zip(labels, grid.cells):
        lines.append(f"{label:>{lw}} │" + "".join(_shade(c, peak, color) for c in row))
    lines.append(" " * lw + " └" + "─" * ncols)
    fmt = "%H:%M" if grid.start.date() == grid.end.date() else "%m-%d %H:%M"
    left, right = grid.start.strftime(fmt), grid.end.strftime(fmt) + "Z"
    lines.append(" " * (lw + 2) + left + " " * max(1, ncols - len(left) - len(right)) + right)
    lines.append(f"{grid.events:,} events · each row spans {_si(grid.row_step)} · shading is log-scaled, peak {peak:,}/cell")
    return "\n".join(lines)


def _parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def render_all(query: Query, result: dict, color: bool = False) -> list[str]:
    """One heatmap per HEATMAP calculation (and per group, if the series is grouped)."""
    series = (result.get("data") or {}).get("series") or []
    cols = shutil.get_terminal_size((100, 24)).columns
    out = []
    for calc in query.calculations:
        if calc.op not in NO_TABLE_OPS:
            continue
        groups: dict[tuple, list[tuple[datetime, dict]]] = {}
        for point in series:
            data = point.get("data") or {}
            if isinstance(data.get(calc.label), dict):
                key = tuple(data.get(b) for b in query.breakdowns)
                groups.setdefault(key, []).append((_parse_time(point["time"]), data[calc.label]))
        for key, points in groups.items():
            title = calc.label + "".join(f"  {b}={v}" for b, v in zip(query.breakdowns, key))
            grid = build_grid(points, max_cols=min(120, cols - 12))
            out.append(render_grid(grid, title, color) if grid else f"{title}: no data")
        if not any(isinstance(p.get("data", {}).get(calc.label), dict) for p in series):
            out.append(f"{calc.label}: the result has no heatmap data")
    return out
