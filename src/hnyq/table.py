"""Turn a Honeycomb query result into the Overview-tab table."""

from __future__ import annotations

from .parser import NO_TABLE_OPS, Query

MAX_CELL = 80


def extract(query: Query, result: dict) -> tuple[list[str], list[list[object]]]:
    """Headers and rows: group-by columns first, then each calculation, as on the Overview tab.

    Result row values are dicts keyed by breakdown name and calculation label ("COUNT",
    "P99(duration_ms)"). Keys we didn't predict are appended rather than dropped, and an
    unmatched calculation takes a leftover key in order, so odd labels still show up.
    """
    if result.get("error"):
        raise ValueError(result["error"])
    # each result row wraps its values: {"data": {"service.name": "api", "COUNT": 3}}
    rows = [r["data"] if isinstance(r.get("data"), dict) else r for r in (result.get("data") or {}).get("results") or []]
    skip = {c.label for c in query.calculations if c.op in NO_TABLE_OPS}  # drawn as heatmaps instead
    rows = [{k: v for k, v in r.items() if k not in skip} for r in rows]
    headers = query.columns()
    keys = list(headers)
    seen = set(keys)
    extras: list[str] = []
    for row in rows:
        for k in row:
            if k not in seen:
                seen.add(k)
                extras.append(k)
    missing = [h for h in keys if not any(h in row for row in rows)] if rows else []
    for h, extra in zip(list(missing), list(extras)):  # positional fallback for unexpected labels
        keys[keys.index(h)] = extra
        extras.remove(extra)
    shown_headers = headers + extras
    keys += extras
    return shown_headers, [[row.get(k) for k in keys] for row in rows]


def format_cell(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        if value == int(value) and abs(value) < 1e15:
            return f"{int(value):,}"
        text = f"{value:,.3f}" if abs(value) >= 0.01 else f"{value:.3g}"
        return text.rstrip("0").rstrip(".") if "." in text and "e" not in text else text
    text = str(value).replace("\n", "\\n")
    return text if len(text) <= MAX_CELL else text[: MAX_CELL - 1] + "…"


def render(headers: list[str], rows: list[list[object]], color: bool = False) -> str:
    cells = [[format_cell(v) for v in row] for row in rows]
    numeric = [
        bool(rows) and all(isinstance(r[i], (int, float)) and not isinstance(r[i], bool) for r in rows if r[i] is not None)
        for i in range(len(headers))
    ]
    widths = [max([len(h)] + [len(r[i]) for r in cells]) for i, h in enumerate(headers)]

    def line(left: str, mid: str, right: str) -> str:
        return left + mid.join("─" * (w + 2) for w in widths) + right

    def row_text(values: list[str], header: bool = False) -> str:
        parts = []
        for i, v in enumerate(values):
            padded = v.rjust(widths[i]) if numeric[i] else v.ljust(widths[i])
            parts.append(f" \x1b[1m{padded}\x1b[0m " if header and color else f" {padded} ")
        return "│" + "│".join(parts) + "│"

    out = [line("┌", "┬", "┐"), row_text(headers, header=True), line("├", "┼", "┤")]
    out += [row_text(r) for r in cells]
    out.append(line("└", "┴", "┘"))
    return "\n".join(out)
