"""Tokenizer shared by the parser, the completer and the syntax highlighter."""

from __future__ import annotations

import re
from dataclasses import dataclass

# kinds: word, number, string, ident (quoted name), sym, unterminated
@dataclass(frozen=True)
class Token:
    kind: str
    text: str  # source text
    start: int
    end: int
    value: object = None  # decoded value for string / ident / number tokens

    @property
    def upper(self) -> str:
        return self.text.upper()


_WS = re.compile(r"\s+")
_RUN = re.compile(r"-?\d[\w@$.:/\-]*|[A-Za-z_@$][\w@$.:/\-]*")
_NUMBER = re.compile(r"-?\d+(\.\d+)?([eE][+-]?\d+)?")
_SYMBOLS = ("!=", "<>", ">=", "<=", "(", ")", ",", ";", "=", "<", ">", "*")


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    i, n = 0, len(text)
    while i < n:
        m = _WS.match(text, i)
        if m:
            i = m.end()
            continue
        ch = text[i]
        if ch in "'`\"":
            j = i + 1
            buf: list[str] = []
            while True:
                if j >= n:
                    tokens.append(Token("unterminated", text[i:], i, n, "".join(buf)))
                    return tokens
                if text[j] == ch:
                    if j + 1 < n and text[j + 1] == ch:  # doubled quote escapes itself
                        buf.append(ch)
                        j += 2
                        continue
                    break
                buf.append(text[j])
                j += 1
            kind = "string" if ch == "'" else "ident"
            tokens.append(Token(kind, text[i : j + 1], i, j + 1, "".join(buf)))
            i = j + 1
            continue
        m = _RUN.match(text, i)
        if m:
            word = m.group()
            if _NUMBER.fullmatch(word):
                num = float(word) if re.search(r"[.eE]", word) else int(word)
                tokens.append(Token("number", word, i, m.end(), num))
            else:
                tokens.append(Token("word", word, i, m.end()))
            i = m.end()
            continue
        for sym in _SYMBOLS:
            if text.startswith(sym, i):
                tokens.append(Token("sym", sym, i, i + len(sym)))
                i += len(sym)
                break
        else:
            raise LexError(f"unexpected character {ch!r}", i)
    return tokens


class LexError(Exception):
    def __init__(self, message: str, pos: int):
        super().__init__(message)
        self.message = message
        self.pos = pos


def tokenize_lenient(text: str) -> list[Token]:
    """Tokenize, turning unknown characters into one-char 'bad' tokens (for highlighting)."""
    tokens: list[Token] = []
    pos = 0
    while pos < len(text):
        try:
            rest = tokenize(text[pos:])
        except LexError as e:
            rest = tokenize(text[pos : pos + e.pos])
            tokens.extend(_shift(rest, pos))
            tokens.append(Token("bad", text[pos + e.pos], pos + e.pos, pos + e.pos + 1))
            pos += e.pos + 1
            continue
        tokens.extend(_shift(rest, pos))
        break
    return tokens


def _shift(tokens: list[Token], by: int) -> list[Token]:
    return [Token(t.kind, t.text, t.start + by, t.end + by, t.value) for t in tokens]


def split_statements(text: str) -> list[str]:
    """Split a script on top-level semicolons (ignoring those inside quotes)."""
    out, start = [], 0
    for t in tokenize(text):
        if t.kind == "sym" and t.text == ";":
            out.append(text[start : t.end])
            start = t.end
    if text[start:].strip():
        out.append(text[start:])
    return [s.strip() for s in out if s.strip() and s.strip() != ";"]
