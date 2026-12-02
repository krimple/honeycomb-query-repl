"""Cached dataset / column metadata used for completion."""

from __future__ import annotations

import threading
from dataclasses import dataclass

from concurrent.futures import ThreadPoolExecutor

from .client import ALL_DATASETS, ApiError, Client

NUMERIC_TYPES = {"float", "integer", "calculated"}  # calculated fields: type unknown, so allow


@dataclass(frozen=True)
class Column:
    name: str
    type: str


class Schema:
    def __init__(self, client: Client | None):
        self.client = client
        self._lock = threading.Lock()
        self._datasets: list[tuple[str, str]] | None = None  # (slug, name)
        self._columns: dict[str, list[Column]] = {}
        self.last_error = ""

    def clear(self) -> None:
        with self._lock:
            self._datasets, self._columns = None, {}

    def datasets(self) -> list[tuple[str, str]]:
        with self._lock:
            if self._datasets is None and self.client:
                try:
                    items = self.client.datasets()
                    self._datasets = sorted((d["slug"], d.get("name", "")) for d in items)
                except ApiError as e:
                    self.last_error = e.message
                    return []
            return self._datasets or []

    def known_dataset(self, slug: str | None) -> bool:
        return bool(slug) and (slug == ALL_DATASETS or slug in {s for s, _ in self.datasets()})

    def columns(self, dataset: str | None) -> list[Column]:
        if not dataset or not self.client:
            return []
        with self._lock:
            if dataset not in self._columns:
                try:
                    self._columns[dataset] = self._fetch_columns(dataset)
                except ApiError as e:
                    self.last_error = e.message
                    return []
            return self._columns[dataset]

    def _fetch_columns(self, dataset: str) -> list[Column]:
        """Columns of one dataset, or the union over every dataset for __all__."""
        assert self.client
        if dataset == ALL_DATASETS:
            if self._datasets is None:
                self._datasets = sorted((d["slug"], d.get("name", "")) for d in self.client.datasets())
            raw: list[dict] = []
            with ThreadPoolExecutor(max_workers=8) as pool:
                for cols in pool.map(self.client.columns, [slug for slug, _ in self._datasets]):
                    raw += cols
        else:
            raw = self.client.columns(dataset)
        by_name = {c["key_name"]: Column(c["key_name"], c.get("type", "string")) for c in raw if not c.get("hidden")}
        try:
            for d in self.client.calculated_fields(dataset):
                by_name.setdefault(d["alias"], Column(d["alias"], "calculated"))
        except ApiError:
            pass  # calculated fields are a nice-to-have
        return sorted(by_name.values(), key=lambda c: c.name.lower())
