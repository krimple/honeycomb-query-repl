"""SQL-ish query language -> Honeycomb query specification.

The same recursive-descent parser serves two purposes:

* ``parse(text)`` turns a finished statement into a :class:`Query`.
* ``analyze(text_before_cursor)`` runs the parser over an unfinished statement. Every
  time the parser looks for something at the end of the input it records what it would
  have accepted there (``Parser.expected``); those records drive tab completion.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .lexer import LexError, Token, tokenize

# --------------------------------------------------------------------------- vocabulary

# op -> description. Order is the order shown in completion menus.
CALC_OPS: dict[str, str] = {
    "COUNT": "number of events",
    "COUNT_DISTINCT": "distinct values of a column",
    "SUM": "sum of a numeric column",
    "AVG": "average of a numeric column",
    "MAX": "maximum of a numeric column",
    "MIN": "minimum of a numeric column",
    "P50": "median",
    "P75": "75th percentile",
    "P90": "90th percentile",
    "P95": "95th percentile",
    "P99": "99th percentile",
    "P999": "99.9th percentile",
    "P001": "0.1th percentile",
    "P01": "1st percentile",
    "P05": "5th percentile",
    "P10": "10th percentile",
    "P20": "20th percentile",
    "P25": "25th percentile",
    "P80": "80th percentile",
    "HEATMAP": "distribution of values over time (drawn as a heatmap)",
    "CONCURRENCY": "concurrent spans",
    "RATE_AVG": "average per-second rate",
    "RATE_SUM": "summed per-second rate",
    "RATE_MAX": "maximum per-second rate",
    "COUNT_DATAPOINTS": "metrics datasets: datapoints ingested",
    "HISTOGRAM_COUNT": "metrics datasets: histogram observations",
}
NO_COLUMN_OPS = {"CONCURRENCY"}
OPTIONAL_COLUMN_OPS = {"COUNT", "COUNT_DATAPOINTS"}
BARE_OPS = {"COUNT", "CONCURRENCY"}  # may be written without parentheses
ANY_TYPE_OPS = {"COUNT", "COUNT_DISTINCT", "COUNT_DATAPOINTS", "HISTOGRAM_COUNT"}  # column may be non-numeric
NO_TABLE_OPS = {"HEATMAP"}  # lives in the time series, so it has no column in the results table

# (phrase, API op, shown in completions)
FILTER_OPS: list[tuple[list[str], str, bool]] = [
    (["="], "=", True),
    (["!="], "!=", True),
    (["<>"], "!=", False),
    ([">"], ">", True),
    ([">="], ">=", True),
    (["<"], "<", True),
    (["<="], "<=", True),
    (["CONTAINS"], "contains", True),
    (["DOES", "NOT", "CONTAIN"], "does-not-contain", True),
    (["STARTS", "WITH"], "starts-with", True),
    (["DOES", "NOT", "START", "WITH"], "does-not-start-with", True),
    (["ENDS", "WITH"], "ends-with", True),
    (["DOES", "NOT", "END", "WITH"], "does-not-end-with", True),
    (["EXISTS"], "exists", True),
    (["DOES", "NOT", "EXIST"], "does-not-exist", True),
    (["IN"], "in", True),
    (["NOT", "IN"], "not-in", True),
]
VALUELESS_FILTER_OPS = {"exists", "does-not-exist"}
LIST_FILTER_OPS = {"in", "not-in"}
HAVING_OPS = [(["="], "=", True), (["!="], "!=", True), (["<>"], "!=", False), ([">="], ">=", True),
              (["<="], "<=", True), ([">"], ">", True), (["<"], "<", True)]  # fmt: skip

RESERVED = {
    "SELECT", "FROM", "WHERE", "GROUP", "BY", "HAVING", "ORDER", "LIMIT",
    "LAST", "SINCE", "UNTIL", "AND", "OR", "ASC", "DESC",
}  # fmt: skip

# name, words, rank (None = may appear anywhere). Clauses are accepted in any order, but
# completion only suggests them in this canonical order.
CLAUSES: list[tuple[str, list[str], int | None]] = [
    ("from", ["FROM"], 1),
    ("where", ["WHERE"], 2),
    ("group", ["GROUP", "BY"], 3),
    ("having", ["HAVING"], 4),
    ("order", ["ORDER", "BY"], 5),
    ("limit", ["LIMIT"], None),
    ("last", ["LAST"], None),
    ("since", ["SINCE"], None),
    ("until", ["UNTIL"], None),
]
DURATION_HINTS = ["30m", "1h", "2h", "6h", "24h", "7d"]
_DURATION = re.compile(r"(\d+)([smhdw])")
_DURATION_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_PLAIN_IDENT = re.compile(r"[A-Za-z_@$][\w@$.:/\-]*")


# --------------------------------------------------------------------------- model


class ParseError(Exception):
    def __init__(self, message: str, start: int, end: int | None = None):
        super().__init__(message)
        self.message = message
        self.start = start
        self.end = start if end is None else end


@dataclass(frozen=True)
class Expect:
    """Something the parser would accept at the end of the input."""

    kind: str  # keyword | op | func | term | column | dataset | value
    text: str = ""
    meta: str = ""
    numeric: bool = False  # column: only numeric columns make sense
    close: bool = False  # column: sits inside "(" so insert ")" too
    space: bool = False  # column/dataset/term: a keyword or operator must follow, so add a space


@dataclass(frozen=True)
class Calc:
    op: str
    column: str | None = None

    @property
    def label(self) -> str:
        """Header the API uses for this calculation in result rows."""
        return f"{self.op}({self.column})" if self.column else self.op

    @property
    def source(self) -> str:
        return f"{self.op}({quote_ident(self.column)})" if self.column else self.op

    def api(self) -> dict:
        return {"op": self.op, "column": self.column} if self.column else {"op": self.op}


@dataclass
class Query:
    dataset: str | None = None
    calculations: list[Calc] = field(default_factory=list)
    breakdowns: list[str] = field(default_factory=list)
    filters: list[dict] = field(default_factory=list)
    filter_combination: str = "AND"
    havings: list[dict] = field(default_factory=list)
    orders: list[dict] = field(default_factory=list)
    limit: int | None = None
    time_range: int | None = None
    start_time: int | None = None
    end_time: int | None = None

    def spec(self) -> dict:
        """The Honeycomb Query Specification JSON."""
        out: dict = {"calculations": [c.api() for c in self.calculations]}
        if self.breakdowns:
            out["breakdowns"] = list(self.breakdowns)
        if self.filters:
            out["filters"] = self.filters
            if self.filter_combination == "OR":
                out["filter_combination"] = "OR"
        if self.havings:
            out["havings"] = self.havings
        if self.orders:
            out["orders"] = self.orders
        for key in ("limit", "time_range", "start_time", "end_time"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        return out

    def columns(self) -> list[str]:
        """Result table columns, in the order of the Overview tab: groups, then calculations."""
        return [*self.breakdowns, *(c.label for c in self.calculations if c.op not in NO_TABLE_OPS)]


def quote_ident(name: str) -> str:
    if _PLAIN_IDENT.fullmatch(name) and name.upper() not in RESERVED and name.upper() not in CALC_OPS:
        return name
    return "`" + name.replace("`", "``") + "`"


# --------------------------------------------------------------------------- parser


class Parser:
    def __init__(self, text: str, tokens: list[Token] | None = None):
        self.text = text
        self.tokens = tokenize(text) if tokens is None else tokens
        self.i = 0
        self.expected: list[Expect] = []
        self.hint = ""  # what the parser wanted when it stopped at the end of input
        self.query = Query()
        self.select_columns: list[tuple[str, Token]] = []

    # ---- token helpers

    def _tok(self, k: int = 0) -> Token | None:
        j = self.i + k
        return self.tokens[j] if 0 <= j < len(self.tokens) else None

    def _record(self, *items: Expect) -> None:
        self.expected.extend(items)

    def error(self, message: str, tok: Token | None = None) -> ParseError:
        if tok is None:
            tok = self._tok()
        if tok is None:
            end = len(self.text.rstrip())
            self.hint = message
            return ParseError(message, end, end)
        return ParseError(message, tok.start, tok.end)

    def phrase(self, words: list[str], kind: str = "keyword", record: bool = True) -> bool:
        """Accept a keyword or operator phrase; at the end of input, record what's left of it."""
        for n, word in enumerate(words):
            t = self._tok(n)
            if t is None:
                if record:
                    self._record(Expect(kind, " ".join(words[n:])))
                return False
            if t.kind not in ("word", "sym") or t.upper != word:
                return False
        self.i += len(words)
        return True

    def sym(self, s: str) -> bool:
        t = self._tok()
        if t is not None and t.kind == "sym" and t.text == s:
            self.i += 1
            return True
        return False

    def need_sym(self, s: str, what: str) -> None:
        if not self.sym(s):
            raise self.error(f"expected {s!r} {what}")

    # ---- grammar

    def parse(self) -> tuple[Query, bool]:
        """Parse one statement. Returns the query and whether it was ';'-terminated."""
        for t in self.tokens:
            if t.kind == "unterminated":
                raise self.error(f"unterminated quote; add a closing {t.text[0]}", t)
        if not self.phrase(["SELECT"]):
            raise self.error("a query must start with SELECT")
        self.select_list()
        self.clauses()
        terminated = False
        t = self._tok()
        if t is not None:
            if not (t.kind == "sym" and t.text == ";"):
                raise self.error(f"unexpected {t.text!r}")
            terminated = True
            self.i += 1
            if self._tok() is not None:
                raise self.error("unexpected text after ';'")
        self._finish()
        return self.query, terminated

    def select_list(self) -> None:
        while True:
            start = self._tok()
            term = self.term(allow_column=True, context="select")
            if isinstance(term, Calc):
                if term not in self.query.calculations:
                    self.query.calculations.append(term)
            else:
                self.select_columns.append((term, start))
            if not self.sym(","):
                return

    def _record_funcs(self) -> None:
        for op, desc in CALC_OPS.items():
            self._record(Expect("func", op if op in BARE_OPS else op + "(", desc))

    def _record_selected_terms(self, columns: bool) -> None:
        for c in self.query.calculations:
            self._record(Expect("term", c.source, space=not columns))  # HAVING: a comparison follows
        if columns:
            for b in self.query.breakdowns:
                self._record(Expect("term", quote_ident(b)))

    def term(self, allow_column: bool, context: str):
        """A calculation (``COUNT``, ``P99(col)``) or, if allowed, a plain column name."""
        t = self._tok()
        if t is None:
            if context == "select":
                self._record_funcs()
                self._record(Expect("column"))
                raise self.error("expected a calculation such as COUNT or P99(duration_ms)")
            self._record_selected_terms(columns=context == "order")
            raise self.error("expected a calculation from SELECT" + (" or a GROUP BY column" if context == "order" else ""))
        if t.kind == "word" and t.upper in CALC_OPS:
            return self._call(t.upper)
        if not allow_column:
            raise self.error(f"expected a calculation such as COUNT or P99(column), found {t.text!r}", t)
        return self.column()

    def _call(self, op: str) -> Calc:
        self.i += 1
        if not self.sym("("):
            if op in BARE_OPS:
                return Calc(op)
            raise self.error(f"{op} needs a column: {op}(column)")
        t = self._tok()
        if t is None:
            if op not in NO_COLUMN_OPS:
                self._record(Expect("column", numeric=op not in ANY_TYPE_OPS, close=True))
            raise self.error(f"expected a column for {op}()")
        column: str | None = None
        if t.kind == "sym" and t.text == "*":
            self.i += 1
        elif not (t.kind == "sym" and t.text == ")"):
            column = self.column()
        self.need_sym(")", f"to close {op}(")
        if op in NO_COLUMN_OPS and column is not None:
            raise self.error(f"{op} takes no column", t)
        if column is None and op not in NO_COLUMN_OPS and op not in OPTIONAL_COLUMN_OPS:
            raise self.error(f"{op} needs a column: {op}(column)", t)
        return Calc(op, column)

    def column(self, space: bool = False) -> str:
        t = self._tok()
        if t is None:
            self._record(Expect("column", space=space))
            raise self.error("expected a column name")
        if t.kind == "ident" or (t.kind == "word" and t.upper not in RESERVED):
            self.i += 1
            return t.value if t.kind == "ident" else t.text
        raise self.error(f"expected a column name, found {t.text!r}", t)

    # ---- clauses

    def clauses(self) -> None:
        used: set[str] = set()
        floor = 0
        while True:
            matched = None
            for name, words, rank in CLAUSES:
                suggest = name not in used and (rank is None or rank > floor)
                if self.phrase(words, record=suggest):
                    matched = (name, rank)
                    break
            if matched is None:
                return
            name, rank = matched
            if name in used:
                raise self.error(f"duplicate {name.upper()} clause", self._tok(-1))
            used.add(name)
            if rank is not None:
                floor = max(floor, rank)
            getattr(self, f"clause_{name}")()

    def clause_from(self) -> None:
        t = self._tok()
        if t is None:
            self._record(Expect("dataset", space=True))
            raise self.error("expected a dataset name")
        if t.kind in ("ident", "string") or (t.kind == "word" and t.upper not in RESERVED):
            self.i += 1
            self.query.dataset = t.text if t.kind == "word" else t.value
            return
        raise self.error(f"expected a dataset name, found {t.text!r}", t)

    def clause_group(self) -> None:
        while True:
            col = self.column()
            if col not in self.query.breakdowns:
                self.query.breakdowns.append(col)
            if not self.sym(","):
                return

    def clause_where(self) -> None:
        combo: str | None = None
        while True:
            self.query.filters.append(self.condition())
            word = "AND" if self.phrase(["AND"]) else "OR" if self.phrase(["OR"]) else None
            if word is None:
                break
            if combo not in (None, word):
                raise self.error("Honeycomb can't mix AND and OR in one query; use only one of them", self._tok(-1))
            combo = word
        self.query.filter_combination = combo or "AND"

    def condition(self) -> dict:
        column = self.column(space=True)  # an operator comes next
        for words, api_op, shown in FILTER_OPS:
            if self.phrase(words, kind="op", record=shown):
                break
        else:
            raise self.error(f"expected an operator after {column}")
        if api_op in VALUELESS_FILTER_OPS:
            return {"column": column, "op": api_op}
        if api_op in LIST_FILTER_OPS:
            self.need_sym("(", f"to start the {api_op.upper().replace('-', ' ')} list")
            values = [self.value()]
            while self.sym(","):
                values.append(self.value())
            self.need_sym(")", "to close the list")
            return {"column": column, "op": api_op, "value": values}
        return {"column": column, "op": api_op, "value": self.value()}

    def value(self):
        t = self._tok()
        if t is None:
            raise self.error("expected a value: a number, 'string' or true/false")
        if t.kind in ("string", "number"):
            self.i += 1
            return t.value
        if t.kind == "word" and t.text.lower() in ("true", "false"):
            self.i += 1
            return t.text.lower() == "true"
        raise self.error(f"expected a value (quote strings: 'text'), found {t.text!r}", t)

    def clause_having(self) -> None:
        while True:
            start = self._tok()
            calc = self.term(allow_column=False, context="having")
            for words, api_op, shown in HAVING_OPS:
                if self.phrase(words, kind="op", record=shown):
                    break
            else:
                raise self.error(f"expected a comparison after {calc.source}")
            t = self._tok()
            if t is None:
                raise self.error("expected a number")
            if t.kind != "number":
                raise self.error(f"HAVING compares against a number, found {t.text!r}", t)
            self.i += 1
            if calc not in self.query.calculations:
                raise self.error(f"{calc.source} must also appear in SELECT", start)
            self.query.havings.append({"calculate_op": calc.op, **({"column": calc.column} if calc.column else {}), "op": api_op, "value": t.value})
            if not self.phrase(["AND"]):
                return

    def clause_order(self) -> None:
        while True:
            start = self._tok()
            term = self.term(allow_column=True, context="order")
            direction = "ascending"
            if self.phrase(["DESC"]):
                direction = "descending"
            else:
                self.phrase(["ASC"])
            if isinstance(term, Calc):
                if term not in self.query.calculations:
                    raise self.error(f"{term.source} must also appear in SELECT", start)
                order = {**term.api(), "order": direction}
            else:
                if term not in self.query.breakdowns:
                    raise self.error(f"{quote_ident(term)} must also appear in GROUP BY", start)
                order = {"column": term, "order": direction}
            self.query.orders.append(order)
            if not self.sym(","):
                return

    def clause_limit(self) -> None:
        t = self._tok()
        if t is None:
            raise self.error("expected a row limit, e.g. LIMIT 100")
        if t.kind != "number" or not isinstance(t.value, int) or not 1 <= t.value <= 10000:
            raise self.error("LIMIT must be a whole number from 1 to 10000", t)
        self.i += 1
        self.query.limit = t.value

    def clause_last(self) -> None:
        t = self._tok()
        if t is None:
            for d in DURATION_HINTS:
                self._record(Expect("value", d))
            raise self.error("expected a duration such as 30m, 2h or 7d")
        self.i += 1
        m = _DURATION.fullmatch(t.text.lower())
        if m:
            self.query.time_range = int(m.group(1)) * _DURATION_SECONDS[m.group(2)]
        elif t.kind == "number" and isinstance(t.value, int) and t.value > 0:
            self.query.time_range = t.value  # bare number = seconds
        else:
            raise self.error("expected a duration such as 30m, 2h or 7d", t)

    def _timestamp(self, after: str) -> int:
        t = self._tok()
        if t is None:
            raise self.error(f"expected a time after {after}: '2026-12-01T09:30:00Z', epoch seconds or now")
        self.i += 1
        if t.kind == "number" and isinstance(t.value, int):
            return t.value
        text = str(t.value if t.kind == "string" else t.text)
        if text.lower() == "now":
            return int(datetime.now(timezone.utc).timestamp())
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
        except ValueError:
            raise self.error(f"can't read {text!r} as a time; use ISO 8601 (2026-12-01T09:30:00Z) or epoch seconds", t) from None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)  # naive times are UTC
        return int(dt.timestamp())

    def clause_since(self) -> None:
        self.query.start_time = self._timestamp("SINCE")

    def clause_until(self) -> None:
        self.query.end_time = self._timestamp("UNTIL")

    # ---- validation

    def _finish(self) -> None:
        q = self.query
        for name, tok in self.select_columns:
            if name not in q.breakdowns:
                raise self.error(f"{quote_ident(name)} is selected but not in GROUP BY", tok)
        if not q.calculations:
            q.calculations.append(Calc("COUNT"))  # the same default Honeycomb applies
        if q.start_time and q.end_time and q.time_range:
            raise ParseError("use at most two of LAST, SINCE and UNTIL", 0, len(self.text))
        if q.start_time and q.end_time and q.start_time >= q.end_time:
            raise ParseError("SINCE must be earlier than UNTIL", 0, len(self.text))


# --------------------------------------------------------------------------- entry points


def parse(text: str) -> tuple[Query, bool]:
    """Parse a statement. Returns the query and whether it ended with ';'.

    Raises ParseError.
    """
    try:
        return Parser(text).parse()
    except LexError as e:
        raise ParseError(e.message, e.pos, e.pos + 1) from None


@dataclass
class Analysis:
    expected: list[Expect]
    prefix: str  # the partially typed word being completed
    hint: str  # description of what's needed next (for the toolbar)
    query: Query  # whatever was parsed so far


def analyze(text_before_cursor: str) -> Analysis:
    """Work out what could come next at the end of an unfinished statement."""
    text = text_before_cursor
    try:
        tokens = tokenize(text)
    except LexError:
        return Analysis([], "", "", Query())
    for idx in range(len(tokens) - 1, -1, -1):  # only the statement being typed matters
        if tokens[idx].kind == "sym" and tokens[idx].text == ";":
            tokens = tokens[idx + 1 :]
            break
    if tokens and tokens[-1].kind == "unterminated":
        return Analysis([], "", "", Query())  # inside a quoted string: nothing to suggest
    prefix = ""
    if tokens and tokens[-1].kind in ("word", "number") and tokens[-1].end == len(text):
        prefix = tokens.pop().text
    p = Parser(text, tokens)
    try:
        p.parse()
    except ParseError:
        pass
    return Analysis(p.expected, prefix, p.hint, p.query)
