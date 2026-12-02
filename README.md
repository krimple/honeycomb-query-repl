# hnyq

A SQL-style shell for [Honeycomb](https://www.honeycomb.io) queries, with tab completion.

You type SQL; `hnyq` turns it into a Honeycomb query specification, runs it through the Query API,
and prints the result as the same table you see on the **Overview** tab (group-by columns first, then
one column per calculation). `HEATMAP` calculations are drawn as a terminal heatmap.

```
hnyq> SELECT service.name, COUNT, P99(duration_ms) WHERE http.status_code >= 500
  ..> GROUP BY service.name ORDER BY COUNT DESC LIMIT 5 LAST 1h;
┌──────────────┬────────┬──────────────────┐
│ service.name │  COUNT │ P99(duration_ms) │
├──────────────┼────────┼──────────────────┤
│ api          │ 12,873 │          857.031 │
│ web          │  4,021 │            120.5 │
└──────────────┴────────┴──────────────────┘
2 rows in 1.1s  https://ui.honeycomb.io/...
```

## Contents

- [Setup](#setup) · [Running](#running) · [Using the prompt](#using-the-prompt)
- [Query language](#query-language) · [Results](#results) · [Heatmaps](#heatmaps)
- [Scripting](#scripting) · [Configuration](#configuration) · [How it works](#how-it-works)
- [Limits and gotchas](#limits-and-gotchas) · [Development](#development)

## Setup

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/).

1. In Honeycomb, create an API key with the **Run Queries** permission
   (Settings → Environments → API Keys). A key belongs to one environment, and queries run in it.
   Listing datasets and columns for completion also needs read access to those; a standard
   configuration key has it.
2. Export it:

   ```bash
   export HONEYCOMB_API_KEY=...
   export HONEYCOMB_API_ENDPOINT=https://api.eu1.honeycomb.io   # EU region only; or pass --eu
   ```

3. Run it from a checkout (`uv run hnyq`), or install the command: `uv tool install .` then `hnyq`.

## Running

```
hnyq [-d DATASET] [-e QUERY] [--eu] [--dry-run] [--no-json] [--raw]
```

| Option | Meaning |
| --- | --- |
| *(none)* | Interactive shell. If stdin is not a terminal, run the statements read from stdin instead. |
| `-d`, `--dataset` | Default dataset (slug) for queries with no `FROM`. **Without it, queries run against `__all__`: every dataset in the environment.** |
| `-e`, `--execute` | Run the `;`-separated statements and exit (exit code 1 if any failed). |
| `--eu` | Use `https://api.eu1.honeycomb.io`. |
| `--dry-run` | Print the query JSON only. No API key or network needed. |
| `--no-json` | Don't echo the query JSON before results. |
| `--raw` | Also print the full result JSON from the API (useful for debugging, or to see what Honeycomb returned). |

On start-up the shell calls `GET /1/auth` to check the key and shows `team/environment` in the toolbar.

## Using the prompt

Type a query across as many lines as you like. **End it with `;` and press Enter to run it.** Enter without a
trailing `;` inserts a new line. `Ctrl-C` clears the line, `Ctrl-D` quits, and Up/Down on an empty menu
browse history (kept in `~/.hnyq_history`).

If the query has an error, it is not run. The cursor jumps to the problem and the toolbar says what is wrong.
You can put several statements in one entry (`...; ...;`).

### Completion

Suggestions pop up as you type. **Up/Down** moves in the menu, **Tab** accepts (the first match if nothing is
highlighted), and **Ctrl-Space** opens the menu on demand. After Tab inserts a keyword, operator or `(`, the menu for the
next token opens immediately, so you can often write a query with only Tab and a few characters.
Matching is case-insensitive and also finds substrings (type `status` to find `http.status_code`).

| Cursor is after | Suggestions |
| --- | --- |
| *(start)* | `SELECT` |
| `SELECT` or `,` | calculations (`COUNT`, `COUNT_DISTINCT(`, `SUM(`, `P99(`, `HEATMAP(` …) with descriptions, then columns |
| `P99(` | numeric columns only (`COUNT(`, `COUNT_DISTINCT(` offer all columns); the closing `)` is added |
| `FROM` | `__all__`, then datasets |
| `WHERE`, `AND`, `OR` | columns; after the column, the filter operators (`=`, `STARTS WITH`, `DOES NOT EXIST`, …) |
| `GROUP BY` | columns |
| `HAVING` | the calculations you wrote in `SELECT` |
| `ORDER BY` | those calculations and your `GROUP BY` columns; then `ASC` / `DESC` |
| `LAST` | `30m`, `1h`, `2h`, `6h`, `24h`, `7d` |
| a finished clause | the clauses that can follow, in SQL order (`WHERE` is not offered after `GROUP BY`) |
| a quoted string | nothing |

Columns come from the dataset named in `FROM` (even if you type `FROM` after the cursor position), otherwise from the
default dataset. For `__all__` the menu offers the union of the columns of all datasets, fetched on first use
(this can take a few seconds in an environment with many datasets). Calculated fields are included, hidden
columns are not, and the menu shows each column's type beside its name. Datasets and columns are
cached for the session; `\refresh` reloads them.

The bottom toolbar shows the current dataset, `team/environment`, and what the parser expects next.

### Shell commands

| Command | Does |
| --- | --- |
| `\use <dataset>` | Set the default dataset (`\use __all__` to go back to every dataset; `\use` alone shows it). |
| `\datasets` | List datasets. |
| `\columns [dataset]` | List columns and types (of the default dataset if none is given). |
| `\json on\|off` | Show or hide the query JSON echoed before results. |
| `\raw on\|off` | Show or hide the full API result JSON. |
| `\refresh` | Clear the dataset and column caches. |
| `\help`, `\quit` | Help, exit. |

## Query language

```sql
SELECT service.name, COUNT, P99(duration_ms)      -- calculations; plain columns must be in GROUP BY
FROM my-dataset                                    -- optional; default is the -d dataset or __all__
WHERE http.status_code >= 500 AND name STARTS WITH 'GET'
GROUP BY service.name
HAVING COUNT > 10
ORDER BY P99(duration_ms) DESC, service.name
LIMIT 20
LAST 2h;
```

Keywords and calculation names are case-insensitive; column and dataset names are not. `--` comments are **not**
supported.

### SELECT

Calculations:

| Syntax | Notes |
| --- | --- |
| `COUNT`, `COUNT(*)`, `COUNT()` | Number of events. `COUNT(column)` is accepted too. |
| `COUNT_DISTINCT(col)` | Distinct values. |
| `SUM(col)`, `AVG(col)`, `MAX(col)`, `MIN(col)` | Numeric columns. |
| `P50`, `P75`, `P90`, `P95`, `P99`, `P999`, `P001`, `P01`, `P05`, `P10`, `P20`, `P25`, `P80` `(col)` | Percentiles. |
| `CONCURRENCY` | No column. |
| `RATE_AVG(col)`, `RATE_SUM(col)`, `RATE_MAX(col)` | Per-second rates. Not for metrics datasets. |
| `COUNT_DATAPOINTS`, `HISTOGRAM_COUNT(col)` | Metrics datasets only. |
| `HEATMAP(col)` | See [Heatmaps](#heatmaps). |

A plain column in `SELECT` is allowed only if it is also in `GROUP BY`. With no calculation at all, `COUNT` is added
(as Honeycomb does). Honeycomb's result always puts group-by columns first, so `SELECT` order does not change
the column order. Duplicate calculations are removed.

### WHERE

`column op value`, joined with `AND` **or** `OR`. Honeycomb has a single `filter_combination` for the whole query, so
mixing `AND` and `OR` is an error. There is no parenthesised grouping.

| Operator | API `op` |
| --- | --- |
| `=`  `!=` (or `<>`)  `<`  `<=`  `>`  `>=` | same |
| `CONTAINS` / `DOES NOT CONTAIN` | `contains` / `does-not-contain` |
| `STARTS WITH` / `DOES NOT START WITH` | `starts-with` / `does-not-start-with` |
| `ENDS WITH` / `DOES NOT END WITH` | `ends-with` / `does-not-end-with` |
| `EXISTS` / `DOES NOT EXIST` | `exists` / `does-not-exist` (no value) |
| `IN (a, b)` / `NOT IN (a, b)` | `in` / `not-in` |

Values: `'strings'` (a quote is written `''`), numbers (`500`, `1.5`, `-3`), `true` / `false`. An unquoted word is an
error ("quote strings"), not a column reference. Column names with spaces or other odd characters go in
`` `backticks` `` (or `"double quotes"`). Names may contain `.` `-` `:` `/` `@` `$`, so `service.name` and
`app.request-id` need no quoting. Relational fields such as `root.name` work as ordinary names.

### GROUP BY, HAVING, ORDER BY, LIMIT

- `GROUP BY a, b` becomes `breakdowns`.
- `HAVING calc op number [AND ...]` filters groups. The calculation must also appear in `SELECT`. `op` is
  `= != <> < <= > >=`. Havings are always ANDed.
- `ORDER BY term [ASC|DESC], ...` where a term is a calculation from `SELECT` or a `GROUP BY` column. Default is `ASC`.
- `LIMIT n`, a whole number from 1 to 10000. Honeycomb's default of 100 applies if you omit it.

### Time

| Clause | Meaning |
| --- | --- |
| `LAST 30s \| 15m \| 2h \| 7d \| 1w` | Relative range ending now (a bare number is seconds). Becomes `time_range`. |
| `SINCE <time>` | Absolute start → `start_time`. |
| `UNTIL <time>` | Absolute end → `end_time`. |

`<time>` is an ISO 8601 timestamp (`'2026-12-01T09:30:00Z'`, or just `2026-12-01`), epoch seconds, or `now`. Times
without a zone are **UTC**. Use at most two of `LAST`, `SINCE`, `UNTIL`: `SINCE x LAST 1h` is `x` to `x + 1h`;
`UNTIL y LAST 1h` is the hour before `y`. With none, Honeycomb uses the last 2 hours. Honeycomb allows at most 7 days.

### Clause order

Clauses are accepted in any order, but completion only suggests them in the usual SQL order (`FROM`, `WHERE`,
`GROUP BY`, `HAVING`, `ORDER BY`), with `LIMIT`, `LAST`, `SINCE`, `UNTIL` always available. Repeating a clause is an
error.

### What the JSON looks like

The query above becomes the body of `POST /1/queries/my-dataset`. Every query is echoed in this form before it runs
unless you pass `--no-json` or `\json off`.

```json
{
  "calculations": [{"op": "COUNT"}, {"op": "P99", "column": "duration_ms"}],
  "breakdowns": ["service.name"],
  "filters": [
    {"column": "http.status_code", "op": ">=", "value": 500},
    {"column": "name", "op": "starts-with", "value": "GET"}
  ],
  "havings": [{"calculate_op": "COUNT", "op": ">", "value": 10}],
  "orders": [
    {"op": "P99", "column": "duration_ms", "order": "descending"},
    {"column": "service.name", "order": "ascending"}
  ],
  "limit": 20,
  "time_range": 7200
}
```

`filter_combination: "OR"` is added when you use `OR`. Errors show the offending text with a caret:

```
error: nope must also appear in GROUP BY
  SELECT COUNT FROM web GROUP BY service.name ORDER BY nope;
                                                       ^^^^
```

## Results

The table has the group-by columns, then one column per calculation, with the column headers Honeycomb
uses for them (`COUNT`, `P99(duration_ms)`). Numbers are right-aligned with thousands separators, floats are
shortened, missing group values show `null`, and cells over 80 characters are cut with `…`. Below the table
you get the row count, the elapsed time, and a link to the same result in the Honeycomb UI.

Honeycomb wraps each result row as `{"data": {...}}`; `hnyq` unwraps it. If a result key does not match a header
`hnyq` predicted, it is shown anyway (an unmatched calculation takes a leftover key in order) rather than dropped.
If Honeycomb says the query failed, you get `query failed: <message>`.

## Heatmaps

```sql
SELECT HEATMAP(duration_ms) FROM my-dataset LAST 2h;
```

For a query containing `HEATMAP`, `hnyq` asks for the time series (normally it skips it for speed) and draws:

```
 263k │                                        ▒    ▒       ▒
 …
92.8k │        ▒▒                ▒   ░          ▒      ▒
    0 │██████████████████▓████████████▓███████████████████████
      └────────────────────────────────────────────────────────
       02:31                                              04:31Z
18,862 events · each row spans 15.5k · shading is log-scaled, peak 412/cell
```

- **Time** runs left to right (slices are squeezed to fit the terminal width); **value** runs bottom to top.
- Shading is **log-scaled** so a few busy cells don't wash out the rest. With colour it is a blue → green → yellow →
  red ramp; without colour (`NO_COLOR`, or not a terminal) it is ` ░▒▓█`.
- Other calculations in the same query print as the usual table, above the heatmap. `HEATMAP` has no table column.
- Honeycomb returns each slice as `{base_value, step_size, counts[50]}`: 50 equal-width buckets, bucket `i` covering
  `base + i·step` up to `base + (i+1)·step`. Because of that, **everything below one bucket width shares the bottom
  row**, and for latency data that is usually most events. Honeycomb does not return finer detail through the API.
- With `GROUP BY`, one heatmap per group is drawn. This is untested against real data.

## Scripting

```bash
hnyq -e "SELECT COUNT FROM web GROUP BY service.name;"      # run and exit
hnyq -d web -e "SELECT COUNT; SELECT P99(duration_ms);"     # several statements
echo "SELECT COUNT FROM web;" | hnyq --no-json              # statements from stdin
hnyq --dry-run -e "SELECT COUNT GROUP BY a LAST 1h;"        # print the JSON only
```

Output goes to stdout and errors to stderr, so `hnyq --no-json -e ... > out.txt` captures the table only.
Exit code is 0 only if every statement succeeded.

## Configuration

| Variable | Meaning |
| --- | --- |
| `HONEYCOMB_API_KEY` | API key. Without it, the shell starts in `--dry-run` mode with no schema completion. |
| `HONEYCOMB_API_ENDPOINT` | API base URL; overrides `--eu`. Default `https://api.honeycomb.io`. |
| `HNYQ_HISTORY` | History file. Default `~/.hnyq_history`. |
| `NO_COLOR` | Disable colour in output and the prompt. |

## How it works

```
 text ──lexer──▶ tokens ──parser──▶ Query ──.spec()──▶ query JSON ──client──▶ Honeycomb API
                    │                  ▲                                          │
                    │                  └──────── table.extract / heatmap ◀────────┘
                    └─ same parser, run on the text before the cursor ─▶ completions
```

Running a statement makes these calls (`{ds}` is the dataset slug or `__all__`):

1. `POST /1/queries/{ds}` with the query JSON, which returns a query id.
2. `POST /1/query_results/{ds}` with `{"query_id", "disable_series": true}` (`false` for heatmaps), which returns a result id.
3. `GET /1/query_results/{ds}/{id}` repeatedly (0.3 s backing off to 2 s, up to 120 s) until `complete` is true.

Completion also uses `GET /1/datasets`, `GET /1/columns/{ds}` and `GET /1/derived_columns/{ds}`.

| File | Role |
| --- | --- |
| `src/hnyq/lexer.py` | Tokenizer (strings, `` `quoted` `` names, numbers, symbols) and statement splitting on `;`. |
| `src/hnyq/parser.py` | Recursive-descent parser, the query model, and `analyze()` for completion. |
| `src/hnyq/completion.py` | prompt_toolkit completer, syntax highlighting, backslash-command completion. |
| `src/hnyq/schema.py` | Cached datasets and columns; the `__all__` union. |
| `src/hnyq/client.py` | Stdlib HTTP client: auth, schema, create/run/poll queries. |
| `src/hnyq/session.py` | Runs one statement end to end and prints errors, JSON, table, heatmap. |
| `src/hnyq/table.py`, `heatmap.py` | Result rendering. |
| `src/hnyq/repl.py`, `cli.py` | The interactive prompt (keys, validation, commands) and the command line. |

**One parser for two jobs.** The same parser parses finished queries and drives completion. Whenever it looks for
something at the end of the text before the cursor, it records what it would have accepted there, and those records
are the suggestions. A new clause or operator is therefore completed as soon as it is parsed, with no second
grammar to keep in sync.

## Limits and gotchas

- **One `AND`/`OR` per query**, no parentheses (an API limit).
- **7 days maximum** per query; Honeycomb returns a 400 beyond that.
- **`LIMIT` above 1000** is sent when running the result (`limit` on `query_results`, up to 10000), and the saved query
  is created with 1000, because Honeycomb only allows the larger limit on a run.
- **Every run creates a saved query** in Honeycomb (`POST /1/queries`); this is how the Query API works.
- **Rate limits:** the Query API is rate limited. A `429` shows as `rate limited; retry in Ns`.
- **`__all__`** queries need an environment-based key; it may not work with Classic keys. Use `-d` there.
- **Auth errors** (`401`) usually mean the wrong key or region: try `--eu`.
- **Column completion needs the dataset to exist**: a typo in `FROM` simply gives no column suggestions; the
  query then fails at the API with Honeycomb's message.
- Not supported: `HEATMAP` in `HAVING`/`ORDER BY`, formulas, calculated fields defined inline, relative offsets
  (`compare_time_offset_seconds`), `usage_mode`, and comments.

## Development

```bash
uv sync
uv run pytest                      # 49 tests, no network
uv run python tests/fake_honeycomb.py                      # prints a URL for a fake API
HONEYCOMB_API_KEY=key HONEYCOMB_API_ENDPOINT=<that url> uv run hnyq   # try the shell offline
```

- `tests/test_parser.py`: query → JSON mapping and error positions.
- `tests/test_completion.py`: what is suggested after each clause.
- `tests/test_run.py`: the API call sequence, table layout and errors, against the fake server.
- `tests/test_heatmap.py` with `tests/fixtures/heatmap_result.json`: a real `HEATMAP` response (every 16th slice of a 2-hour query).

The fake server returns fixed rows whatever the query, so use it to try keys and completion, not to check results.
