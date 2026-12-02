# hnyq

A SQL-style shell for Honeycomb queries, with tab completion.

```
export HONEYCOMB_API_KEY=...        # needs query permission; use --eu or HONEYCOMB_API_ENDPOINT for EU
uv run hnyq                         # queries every dataset (__all__); or: uv tool install . && hnyq
uv run hnyq -d my-dataset           # default to one dataset instead
```

Type a query and end it with `;`. It is parsed into Honeycomb query JSON, created with
`POST /1/queries/{dataset}`, run with `POST /1/query_results/{dataset}`, polled until complete,
and printed as a table laid out like the Overview tab (group-by columns, then calculations).

```sql
SELECT service.name, COUNT, P99(duration_ms)
FROM my-dataset
WHERE http.status_code >= 500 AND name STARTS WITH 'GET'
GROUP BY service.name
HAVING COUNT > 10
ORDER BY P99(duration_ms) DESC
LIMIT 20
LAST 2h;
```

## Completion

Completions pop up as you type. **Up/Down** moves in the menu, **Tab** accepts (the first
match if nothing is highlighted), **Ctrl-Space** forces the menu.

| After | Offers |
| --- | --- |
| `SELECT` | calculations (`COUNT`, `P99(`, …), then columns |
| `P99(` | numeric columns only (`COUNT_DISTINCT(` offers all) |
| `FROM` | datasets |
| `WHERE` / `GROUP BY` | columns; after a `WHERE` column, the filter operators |
| `HAVING` / `ORDER BY` | the calculations you selected (and group-by columns) |
| a finished clause | the clauses that can come next, in SQL order |

Columns come from the dataset in `FROM` (even if it is typed after the cursor), otherwise the
default from `-d` / `\use`, which is `__all__` (every dataset: completion offers the union of their columns,
fetched on first use). Calculated fields are included.

## Language notes

- Clauses: `FROM`, `WHERE`, `GROUP BY`, `HAVING`, `ORDER BY`, `LIMIT` (≤10000), and time: `LAST 30m|2h|7d`,
  `SINCE '2026-12-01T09:00:00Z'`, `UNTIL now` (UTC; at most two of the three; Honeycomb allows 7 days).
- Filters: `= != < <= > >=`, `CONTAINS`, `STARTS WITH`, `ENDS WITH`, `EXISTS`, `IN (...)`, and the
  negations `DOES NOT CONTAIN/START WITH/END WITH/EXIST`, `NOT IN`. Join with `AND` *or* `OR`
  (Honeycomb has one `filter_combination` per query). Quote strings with `'…'`, odd column names with `` `…` ``.
- Plain columns in `SELECT` must be in `GROUP BY`. No calculation means `COUNT`, as in Honeycomb.
- `SELECT HEATMAP(duration_ms) ... LAST 1h;` draws a terminal heatmap (time across, value up, log-scaled shading) under the
  table. Honeycomb returns 50 equal-width value buckets, so everything below one bucket width shares the bottom row.
- Commands: `\use <dataset>`, `\datasets`, `\columns [dataset]`, `\json on|off`, `\refresh`, `\help`, `\quit`.

## Scripting

```
hnyq -e "SELECT COUNT FROM web GROUP BY service.name;"   # run and exit
echo "SELECT COUNT FROM web;" | hnyq                     # statements from stdin
hnyq --dry-run -e "..."                                  # print the query JSON only, no API key needed
```

## Development

```
uv run pytest
uv run python tests/fake_honeycomb.py   # fake API for trying the shell offline:
HONEYCOMB_API_KEY=key HONEYCOMB_API_ENDPOINT=<printed url> uv run hnyq -d web
```
