import json

import pytest

from fake_honeycomb import FakeHoneycomb
from hnyq.client import ApiError, Client
from hnyq.parser import parse
from hnyq.schema import Schema
from hnyq.session import Session
from hnyq.table import extract, format_cell, render


@pytest.fixture
def server():
    s = FakeHoneycomb()
    yield s
    s.close()


def make_session(server, **kw):
    client = Client("key", server.url)
    return Session(client=client, schema=Schema(client), **kw)


QUERY = "SELECT service.name, COUNT, P99(duration_ms) FROM web GROUP BY service.name ORDER BY COUNT DESC LIMIT 5 LAST 1h;"


def test_statement_is_submitted_as_query_json_then_polled(server, capsys):
    assert make_session(server).execute(QUERY)
    posts = [(m, p, b) for m, p, b in server.requests if m == "POST"]
    assert posts[0][1] == "/1/queries/web"
    assert posts[0][2] == parse(QUERY)[0].spec()
    assert posts[1][1:] == ("/1/query_results/web", {"query_id": "q1", "disable_series": True, "limit": 5})
    gets = [p for m, p, _ in server.requests if m == "GET"]
    assert gets == ["/1/query_results/web/r1"] * 2  # first poll incomplete, second complete
    out = capsys.readouterr().out
    assert json.loads(out[out.index("{") : out.index("┌")])["time_range"] == 3600


def test_table_matches_overview_layout(server, capsys):
    make_session(server, show_json=False).execute(QUERY)
    out = capsys.readouterr().out.splitlines()
    assert [c.strip() for c in out[1].strip("│").split("│")] == ["service.name", "COUNT", "P99(duration_ms)"]
    assert [c.strip() for c in out[3].strip("│").split("│")] == ["api", "12,873", "857.031"]
    assert [c.strip() for c in out[5].strip("│").split("│")] == ["null", "3", "1"]
    assert "3 rows" in out[-1] and "ui.honeycomb.io/acme/r1" in out[-1]


def test_large_limit_is_applied_when_running_not_creating(server):
    make_session(server, show_json=False).execute("SELECT COUNT FROM web LIMIT 5000;")
    posts = {p: b for m, p, b in server.requests if m == "POST"}
    assert posts["/1/queries/web"]["limit"] == 1000
    assert posts["/1/query_results/web"]["limit"] == 5000


def test_queries_every_dataset_unless_told_otherwise(server):
    make_session(server, show_json=False).execute("SELECT COUNT;")
    assert [p for m, p, _ in server.requests if m == "POST"] == ["/1/queries/__all__", "/1/query_results/__all__"]
    server.requests.clear()
    make_session(server, dataset="web", show_json=False).execute("SELECT COUNT;")
    assert server.requests[0][1] == "/1/queries/web"
    server.requests.clear()
    make_session(server, dataset="web", show_json=False).execute("SELECT COUNT FROM worker-jobs;")
    assert server.requests[0][1] == "/1/queries/worker-jobs"


def test_dry_run_never_calls_the_api(server, capsys):
    assert make_session(server, dry_run=True).execute(QUERY)
    assert server.requests == []
    assert '"op": "P99"' in capsys.readouterr().out


def test_api_errors_are_reported(server, capsys):
    server.fail_with = (400, {"error": "unknown column nope"})
    assert not make_session(server).execute("SELECT COUNT FROM web WHERE nope = 1;")
    assert "HTTP 400: unknown column nope" in capsys.readouterr().err
    with pytest.raises(ApiError, match="check HONEYCOMB_API_KEY"):
        Client("bad", server.url).auth()


def test_extract_handles_unexpected_labels_and_empty_results():
    q, _ = parse("SELECT COUNT(x) GROUP BY g;")
    headers, rows = extract(q, {"data": {"results": [{"data": {"g": "a", "COUNT": 4}}]}})
    assert headers == ["g", "COUNT(x)"] and rows == [["a", 4]]  # label differs: matched by position
    headers, rows = extract(q, {"data": {"results": [{"data": {"g": "a", "COUNT(x)": 1, "surprise": 2}}]}})
    assert headers == ["g", "COUNT(x)", "surprise"] and rows == [["a", 1, 2]]
    assert extract(q, {"data": {"results": []}}) == (["g", "COUNT(x)"], [])
    with pytest.raises(ValueError, match="boom"):
        extract(q, {"error": "boom"})


def test_rows_wrapped_in_data_are_unpacked():
    q, _ = parse("SELECT SUM(gen_ai.usage.input_tokens) GROUP BY gen_ai.conversation.id;")
    row = {"data": {"SUM(gen_ai.usage.input_tokens)": 14013, "gen_ai.conversation.id": "04d9"}}
    assert extract(q, {"data": {"results": [row]}}) == (
        ["gen_ai.conversation.id", "SUM(gen_ai.usage.input_tokens)"],
        [["04d9", 14013]],
    )


def test_cell_formatting_and_alignment():
    assert [format_cell(v) for v in (1234567, 2.0, 857.03097, 0.000123456, True, None)] == [
        "1,234,567", "2", "857.031", "0.000123", "true", "null",
    ]  # fmt: skip
    text = render(["g", "n"], [["a", 5], ["bb", 12345]])
    assert "│ a  │      5 │" in text and "│ bb │ 12,345 │" in text  # numbers right-aligned


def test_heatmap_runs_with_series_and_raw_prints_the_result(server, capsys):
    s = make_session(server, show_json=False, raw=True)
    assert s.execute("SELECT HEATMAP(duration_ms) FROM web;")
    run = [b for m, p, b in server.requests if m == "POST" and p.startswith("/1/query_results")][0]
    assert run["disable_series"] is False
    out = capsys.readouterr().out
    assert "\"complete\": true" in out
    server.requests.clear()
    s.execute("SELECT COUNT FROM web;")
    run = [b for m, p, b in server.requests if m == "POST" and p.startswith("/1/query_results")][0]
    assert run["disable_series"] is True


def test_use_command_switches_default_dataset(server, capsys):
    from hnyq.repl import _meta

    s = make_session(server)
    assert _meta(s, "\\use web") and s.dataset == "web"
    assert _meta(s, "\\use __all__") and s.dataset == "__all__"
    assert _meta(s, "\\use nope") and s.dataset == "__all__"
    assert "unknown dataset" in capsys.readouterr().err
