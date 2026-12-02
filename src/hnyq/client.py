"""Minimal Honeycomb API client (standard library only)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_ENDPOINT = "https://api.honeycomb.io"
EU_ENDPOINT = "https://api.eu1.honeycomb.io"
ALL_DATASETS = "__all__"  # environment-wide queries
MAX_CREATE_LIMIT = 1000  # larger limits are only allowed when running a query result


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class Client:
    def __init__(self, api_key: str, endpoint: str = DEFAULT_ENDPOINT, timeout: float = 30):
        self.api_key = api_key
        self.endpoint = endpoint.rstrip("/")
        self.timeout = timeout

    def request(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.endpoint + path,
            data=data,
            method=method,
            headers={
                "X-Honeycomb-Team": self.api_key,
                "Content-Type": "application/json",
                "User-Agent": "hnyq/0.1",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raise ApiError(e.code, _error_message(e)) from None
        except urllib.error.URLError as e:
            raise ApiError(0, f"can't reach {self.endpoint}: {e.reason}") from None
        return json.loads(raw) if raw else None

    # ---- schema

    def auth(self) -> dict:
        return self.request("GET", "/1/auth")

    def datasets(self) -> list[dict]:
        return self.request("GET", "/1/datasets")

    def columns(self, dataset: str) -> list[dict]:
        return self.request("GET", f"/1/columns/{_slug(dataset)}")

    def calculated_fields(self, dataset: str) -> list[dict]:
        return self.request("GET", f"/1/derived_columns/{_slug(dataset)}")

    # ---- queries

    def run_query(self, dataset: str, spec: dict, series: bool = False, timeout: float = 120) -> dict:
        """Create the query, start a query result, and poll until it completes."""
        slug = _slug(dataset)
        limit = spec.get("limit")
        create_spec = dict(spec)
        if limit and limit > MAX_CREATE_LIMIT:
            create_spec["limit"] = MAX_CREATE_LIMIT
        query = self.request("POST", f"/1/queries/{slug}", create_spec)
        run: dict = {"query_id": query["id"], "disable_series": not series}
        if limit:
            run["limit"] = limit
        result = self.request("POST", f"/1/query_results/{slug}", run)
        deadline = time.monotonic() + timeout
        delay = 0.3
        while True:
            result = self.request("GET", f"/1/query_results/{slug}/{result['id']}")
            if result.get("complete"):
                return result
            if time.monotonic() > deadline:
                raise ApiError(0, f"query still running after {timeout:.0f}s (result id {result['id']})")
            time.sleep(delay)
            delay = min(delay * 1.5, 2.0)


def _slug(dataset: str) -> str:
    return urllib.parse.quote(dataset, safe="")


def _error_message(e: urllib.error.HTTPError) -> str:
    body = e.read().decode("utf-8", "replace")
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    msg = ""
    if isinstance(payload, dict):
        if isinstance(payload.get("error"), str):
            msg = payload["error"]
        elif isinstance(payload.get("errors"), list):
            msg = "; ".join(str(x.get("detail") or x.get("title") or x) for x in payload["errors"] if x)
    msg = msg or body.strip()[:300] or e.reason
    if e.code == 401:
        msg += " (check HONEYCOMB_API_KEY, and use --eu for EU-region keys)"
    elif e.code == 429:
        retry = e.headers.get("Retry-After")
        msg += f" (rate limited{f'; retry in {retry}s' if retry else ''})"
    return f"HTTP {e.code}: {msg}"
