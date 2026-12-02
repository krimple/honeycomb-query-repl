"""Interactive prompt: completion menu, ';'-terminated multi-line queries, meta commands."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.document import Document
from prompt_toolkit.history import FileHistory, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.shortcuts import CompleteStyle
from prompt_toolkit.styles import Style
from prompt_toolkit.validation import ValidationError, Validator

from .completion import QueryCompleter, QueryLexer
from .lexer import LexError, split_statements
from .parser import ParseError, analyze
from .session import Session, format_error

HELP = """\
Type a query and end it with ';'. Tab completes, Up/Down choose in the menu.

  SELECT COUNT, P99(duration_ms), service.name
  FROM my-dataset            (optional: omit to query every dataset, __all__)
  WHERE http.status_code >= 500 AND name STARTS WITH 'GET'
  GROUP BY service.name
  HAVING COUNT > 10
  ORDER BY P99(duration_ms) DESC
  LIMIT 20
  LAST 2h;

Time:  LAST 30m | 2h | 7d   SINCE '2026-12-01T09:00:00Z'   UNTIL now   (UTC, max 7 days)
Where: = != < <= > >= CONTAINS STARTS WITH ENDS WITH EXISTS IN (...)  (and DOES NOT ...)
       combine with AND or OR (not both). Quote strings with 'single quotes'.
       Quote odd column names with `backticks`.

Commands: \\use <dataset>  \\datasets  \\columns [dataset]  \\json on|off  \\raw on|off  \\refresh  \\help  \\quit
"""

STYLE = Style.from_dict(
    {
        "keyword": "bold ansibrightblue",
        "func": "ansimagenta",
        "string": "ansigreen",
        "number": "ansiyellow",
        "ident": "ansicyan",
        "error": "bg:ansired ansiwhite",
        "bottom-toolbar": "noreverse bg:ansibrightblack ansiwhite",
        "bottom-toolbar.text": "",
    }
)


class _QueryValidator(Validator):
    """Runs when Enter is pressed on a finished statement; moves the cursor to the problem."""

    def __init__(self, session: Session):
        self.session = session

    def validate(self, document: Document) -> None:
        text = document.text
        if text.strip().startswith("\\"):
            return
        try:
            for stmt in split_statements(text):
                self.session.resolve(stmt)
        except ParseError as e:
            offset = text.find(stmt)
            raise ValidationError(offset + e.start, e.message) from None
        except LexError as e:
            raise ValidationError(e.pos, e.message) from None


def _keybindings() -> KeyBindings:
    kb = KeyBindings()

    @kb.add("enter")
    def _(event):
        b = event.current_buffer
        text = b.text.strip()
        if b.complete_state and b.complete_state.current_completion:
            b.complete_state = None  # accept the highlighted completion (already inserted)
        elif not text or text.startswith("\\") or text.endswith(";"):
            b.validate_and_handle()
        else:
            b.insert_text("\n")

    @kb.add("tab")
    def _(event):
        b = event.current_buffer
        if b.complete_state:
            if b.complete_state.current_completion is None:
                b.complete_next()  # no selection yet: take the first match
            b.complete_state = None
        else:
            b.start_completion(select_first=True)
            return
        if b.document.text_before_cursor[-1:] in (" ", "("):
            b.start_completion(select_first=False)  # show what comes next

    @kb.add("c-space")
    def _(event):
        event.current_buffer.start_completion(select_first=False)

    return kb


def run(session: Session, auth_info: str = "") -> None:
    from prompt_toolkit.application import get_app

    completer = QueryCompleter(session.schema, lambda: session.dataset)
    history_path = Path(os.environ.get("HNYQ_HISTORY", Path.home() / ".hnyq_history"))
    try:
        history = FileHistory(str(history_path))
    except OSError:
        history = InMemoryHistory()

    def toolbar():
        doc = get_app().current_buffer.document
        if doc.text.strip().startswith("\\"):
            return " \\help for commands"
        ds = completer.current_dataset(doc)
        parts = [f"dataset: {ds}"]
        if auth_info:
            parts.append(auth_info)
        a = analyze(doc.text_before_cursor)
        parts.append(f"next: {a.hint}" if a.hint and not a.prefix else "end with ; to run")
        return " │ ".join(parts)

    prompt = PromptSession(
        message=lambda: "hnyq> ",
        prompt_continuation=lambda width, line_no, wrap: " " * (width - 3) + "..> ",
        completer=completer,
        complete_while_typing=True,
        complete_in_thread=True,
        complete_style=CompleteStyle.COLUMN,
        reserve_space_for_menu=9,
        lexer=QueryLexer(),
        style=STYLE,
        history=history,
        multiline=True,
        key_bindings=_keybindings(),
        validator=_QueryValidator(session),
        validate_while_typing=False,
        bottom_toolbar=toolbar,
    )

    if session.client:  # warm the dataset list so the first completion is instant
        threading.Thread(target=session.schema.datasets, daemon=True).start()
        threading.Thread(target=session.schema.columns, args=(session.dataset,), daemon=True).start()
    print("hnyq: SQL for Honeycomb. \\help for help, Ctrl-D to quit.")

    while True:
        try:
            text = prompt.prompt().strip()
        except KeyboardInterrupt:
            continue
        except EOFError:
            return
        if not text:
            continue
        if text.startswith("\\"):
            if not _meta(session, text):
                return
            continue
        for stmt in split_statements(text):
            session.execute(stmt)


def _meta(session: Session, line: str) -> bool:
    """Run a backslash command. Returns False to quit."""
    cmd, _, arg = line.partition(" ")
    arg = arg.strip()
    cmd = cmd.lower()
    if cmd in ("\\q", "\\quit", "\\exit"):
        return False
    if cmd in ("\\h", "\\help", "\\?"):
        print(HELP)
    elif cmd == "\\use":
        if not arg:
            print(f"dataset: {session.dataset}")
        elif session.schema.datasets() and not session.schema.known_dataset(arg):
            print(f"error: unknown dataset {arg!r}; \\datasets lists them", file=sys.stderr)
        else:
            session.dataset = arg
            print(f"dataset: {arg}")
    elif cmd == "\\datasets":
        rows = session.schema.datasets()
        for slug, name in rows:
            print(f"{slug}" + (f"  ({name})" if name != slug else ""))
        if not rows:
            print(session.schema.last_error or "no datasets (is HONEYCOMB_API_KEY set?)")
    elif cmd == "\\columns":
        ds = arg or session.dataset
        cols = session.schema.columns(ds)
        for c in cols:
            print(f"{c.name}  {c.type}")
        if not cols:
            print(session.schema.last_error or f"no columns found for {ds}")
    elif cmd == "\\json":
        if arg in ("on", "off"):
            session.show_json = arg == "on"
        print(f"json: {'on' if session.show_json else 'off'}")
    elif cmd == "\\raw":
        if arg in ("on", "off"):
            session.raw = arg == "on"
        print(f"raw: {'on' if session.raw else 'off'}")
    elif cmd == "\\refresh":
        session.schema.clear()
        print("cache cleared")
    else:
        print(f"error: unknown command {cmd}; \\help lists them", file=sys.stderr)
    return True
