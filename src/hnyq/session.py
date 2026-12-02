"""Run statements: parse -> Honeycomb JSON -> API -> table."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass

from .client import ALL_DATASETS, ApiError, Client
from .parser import NO_TABLE_OPS, ParseError, Query, parse
from .schema import Schema
from .heatmap import render_all
from .table import extract, render


def _color(code: str, text: str, enabled: bool) -> str:
    return f"\x1b[{code}m{text}\x1b[0m" if enabled else text


def format_error(text: str, err: ParseError, color: bool = False) -> str:
    """Message plus the offending source line with a caret under the problem."""
    pos = min(err.start, len(text))
    line_start = text.rfind("\n", 0, pos) + 1
    line_end = text.find("\n", pos)
    line = text[line_start : line_end if line_end >= 0 else len(text)]
    width = max(1, min(err.end, line_start + len(line)) - pos)
    caret = " " * (pos - line_start) + "^" * width
    head = _color("1;31", "error:", color)
    return f"{head} {err.message}\n  {line}\n  {_color('31', caret, color)}"


@dataclass
class Session:
    client: Client | None
    schema: Schema
    dataset: str = ALL_DATASETS  # default target when a query has no FROM
    show_json: bool = True
    dry_run: bool = False
    raw: bool = False  # also print the full API result JSON
    color: bool = False

    def resolve(self, text: str) -> tuple[Query, str | None]:
        """Parse and work out the target dataset. Raises ParseError."""
        query, _ = parse(text)
        return query, query.dataset or self.dataset

    def execute(self, text: str, out=None) -> bool:
        """Run one statement; returns False if it failed."""
        out = out or sys.stdout
        try:
            query, dataset = self.resolve(text)
        except ParseError as e:
            print(format_error(text, e, self.color), file=sys.stderr)
            return False
        spec = query.spec()
        if self.show_json or self.dry_run:
            print(_color("2", f"POST /1/queries/{dataset}", self.color), file=out)
            print(_color("2", json.dumps(spec, indent=2), self.color), file=out)
        if self.dry_run:
            return True
        if self.client is None:
            print(_color("1;31", "error:", self.color), "set HONEYCOMB_API_KEY to run queries", file=sys.stderr)
            return False
        started = time.monotonic()
        try:
            result = self.client.run_query(dataset, spec, series=any(c.op in NO_TABLE_OPS for c in query.calculations))
            headers, rows = extract(query, result)
        except ApiError as e:
            print(_color("1;31", "error:", self.color), e.message, file=sys.stderr)
            return False
        except ValueError as e:  # query failed on Honeycomb's side
            print(_color("1;31", "error:", self.color), f"query failed: {e}", file=sys.stderr)
            return False
        except KeyboardInterrupt:
            print("cancelled", file=sys.stderr)
            return False
        if self.raw:
            print(json.dumps(result, indent=2), file=out)
        if headers:
            print(render(headers, rows, self.color), file=out)
        for picture in render_all(query, result, self.color):
            print(picture, file=out)
        elapsed = time.monotonic() - started
        link = (result.get("links") or {}).get("query_url")
        footer = f"{len(rows)} row{'s' if len(rows) != 1 else ''} in {elapsed:.1f}s" + (f"  {link}" if link else "")
        print(_color("2", footer, self.color), file=out)
        return True
