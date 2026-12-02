"""prompt_toolkit completer, highlighter and toolbar driven by the query parser."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.lexers import Lexer

from .lexer import tokenize, tokenize_lenient
from .client import ALL_DATASETS
from .parser import CALC_OPS, RESERVED, Analysis, analyze, quote_ident
from .schema import NUMERIC_TYPES, Schema

META_COMMANDS = {
    "\\use": "set the default dataset",
    "\\datasets": "list datasets",
    "\\columns": "list columns of the current dataset",
    "\\json": "show/hide the query JSON (on|off)",
    "\\raw": "show the full API result JSON (on|off)",
    "\\refresh": "reload dataset and column lists",
    "\\help": "show help",
    "\\quit": "exit",
}


def find_dataset(full_text: str, schema: Schema, default: str) -> str:
    """Dataset to complete columns for: a FROM clause anywhere in the buffer, else the default."""
    try:
        tokens = tokenize(full_text)
    except Exception:
        return default
    for a, b in zip(tokens, tokens[1:]):
        if a.kind == "word" and a.upper == "FROM" and b.kind in ("word", "ident", "string"):
            name = b.text if b.kind == "word" else b.value
            if name == ALL_DATASETS or schema.known_dataset(name):
                return name
    return default


def completions_for(
    analysis: Analysis, schema: Schema, dataset: str | None
) -> list[tuple[str, str, str]]:
    """(insert text, display, meta) candidates matching the typed prefix, best first."""
    prefix = analysis.prefix.lower()
    starts: list[tuple[str, str, str]] = []
    inside: list[tuple[str, str, str]] = []
    seen: set[str] = set()

    def offer(text: str, display: str, meta: str, match: str) -> None:
        if text in seen:
            return
        m = match.lower()
        if m.startswith(prefix):
            starts.append((text, display, meta))
        elif len(prefix) >= 2 and prefix in m:
            inside.append((text, display, meta))
        else:
            return
        seen.add(text)

    for e in analysis.expected:
        if e.kind in ("keyword", "op", "value"):
            offer(e.text + " ", e.text, e.meta, e.text)  # trailing space: ready for the next word
        elif e.kind == "term":
            offer(e.text + (" " if e.space else ""), e.text, e.meta, e.text)
        elif e.kind == "func":
            offer(e.text, e.text.rstrip("("), e.meta, e.text)
        elif e.kind == "dataset":
            for slug, name in [(ALL_DATASETS, "every dataset"), *schema.datasets()]:
                offer(quote_ident(slug) + (" " if e.space else ""), slug, name if name != slug else "dataset", slug)
        elif e.kind == "column":
            for col in schema.columns(dataset):
                if e.numeric and col.type not in NUMERIC_TYPES:
                    continue
                offer(quote_ident(col.name) + (")" if e.close else " " if e.space else ""), col.name, col.type, col.name)
    return starts + inside


def _meta_completions(text: str, schema: Schema, dataset: str | None) -> list[tuple[str, str, str, int]]:
    """Completions for backslash commands: (text, display, meta, start_position)."""
    body = text.lstrip()
    parts = body.split(" ")
    if len(parts) == 1:
        return [(c, c, d, -len(body)) for c, d in META_COMMANDS.items() if c.startswith(body.lower())]
    cmd, arg = parts[0].lower(), parts[-1]
    out: list[tuple[str, str, str, int]] = []
    if cmd in ("\\use", "\\columns"):
        for slug, name in schema.datasets():
            if slug.lower().startswith(arg.lower()):
                out.append((slug, slug, name, -len(arg)))
    elif cmd in ("\\json", "\\raw"):
        out = [(v, v, "", -len(arg)) for v in ("on", "off") if v.startswith(arg.lower())]
    return out


class QueryCompleter(Completer):
    def __init__(self, schema: Schema, get_default_dataset: Callable[[], str]):
        self.schema = schema
        self.get_default_dataset = get_default_dataset

    def current_dataset(self, document: Document) -> str:
        return find_dataset(document.text, self.schema, self.get_default_dataset())

    def get_completions(self, document: Document, complete_event) -> Iterable[Completion]:
        before = document.text_before_cursor
        if before.lstrip().startswith("\\"):
            for text, display, meta, pos in _meta_completions(before, self.schema, self.get_default_dataset()):
                yield Completion(text, start_position=pos, display=display, display_meta=meta)
            return
        analysis = analyze(before)
        dataset = self.current_dataset(document)
        for text, display, meta in completions_for(analysis, self.schema, dataset):
            yield Completion(text, start_position=-len(analysis.prefix), display=display, display_meta=meta)


# --------------------------------------------------------------------------- highlighting

_STYLES = {
    "string": "class:string",
    "number": "class:number",
    "ident": "class:ident",
    "unterminated": "class:string",
    "bad": "class:error",
}


class QueryLexer(Lexer):
    def lex_document(self, document: Document):
        text = document.text
        styles = [""] * len(text)
        for t in tokenize_lenient(text):
            if t.kind == "word":
                style = "class:keyword" if t.upper in RESERVED or t.upper in ("IN", "NOT", "DOES", "CONTAINS", "STARTS", "ENDS", "WITH", "EXISTS", "EXIST", "CONTAIN", "START", "END") else "class:func" if t.upper in CALC_OPS else ""
            else:
                style = _STYLES.get(t.kind, "")
            for i in range(t.start, t.end):
                styles[i] = style
        lines = text.split("\n")
        starts, pos = [], 0
        for ln in lines:
            starts.append(pos)
            pos += len(ln) + 1

        def get_line(i: int):
            ln = lines[i]
            s = starts[i]
            frags: list[tuple[str, str]] = []
            for j, ch in enumerate(ln):
                st = styles[s + j]
                if frags and frags[-1][0] == st:
                    frags[-1] = (st, frags[-1][1] + ch)
                else:
                    frags.append((st, ch))
            return frags

        return get_line
