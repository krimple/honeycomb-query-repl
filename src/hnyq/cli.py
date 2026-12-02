"""Command line entry point."""

from __future__ import annotations

import argparse
import os
import sys

from .client import ALL_DATASETS, DEFAULT_ENDPOINT, EU_ENDPOINT, ApiError, Client
from .lexer import LexError, split_statements
from .schema import Schema
from .session import Session


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="hnyq",
        description="SQL-style Honeycomb query shell. Set HONEYCOMB_API_KEY (and HONEYCOMB_API_ENDPOINT or --eu for EU).",
    )
    ap.add_argument("-d", "--dataset", help="default dataset slug when a query has no FROM (default: __all__, every dataset)")
    ap.add_argument("-e", "--execute", metavar="QUERY", help="run the ';'-separated queries and exit")
    ap.add_argument("--eu", action="store_true", help="use the EU API endpoint")
    ap.add_argument("--dry-run", action="store_true", help="print the query JSON; don't call the API")
    ap.add_argument("--raw", action="store_true", help="also print the full API result JSON")
    ap.add_argument("--no-json", action="store_true", help="don't echo the query JSON before results")
    args = ap.parse_args(argv)

    api_key = os.environ.get("HONEYCOMB_API_KEY", "")
    endpoint = os.environ.get("HONEYCOMB_API_ENDPOINT") or (EU_ENDPOINT if args.eu else DEFAULT_ENDPOINT)
    client = Client(api_key, endpoint) if api_key else None
    color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
    session = Session(
        client=client,
        schema=Schema(client),
        dataset=args.dataset or ALL_DATASETS,
        show_json=not args.no_json,
        dry_run=args.dry_run,
        raw=args.raw,
        color=color,
    )

    script = args.execute
    if script is None and not sys.stdin.isatty():
        script = sys.stdin.read()
    if script is not None:
        try:
            statements = split_statements(script)
        except LexError as e:
            print(f"error: {e.message}", file=sys.stderr)
            return 1
        return 0 if all([session.execute(s) for s in statements]) else 1

    auth_info = ""
    if client and not args.dry_run:
        try:
            auth = client.auth()
            team = (auth.get("team") or {}).get("slug", "")
            env = (auth.get("environment") or {}).get("slug", "")
            auth_info = f"{team}/{env}" if env else team
        except ApiError as e:
            print(f"error: {e.message}", file=sys.stderr)
            return 1
    elif not client and not args.dry_run:
        print("note: HONEYCOMB_API_KEY is not set; running with --dry-run behaviour (no completions from your schema).", file=sys.stderr)
        session.dry_run = True

    from .repl import run

    run(session, auth_info)
    return 0


if __name__ == "__main__":
    sys.exit(main())
