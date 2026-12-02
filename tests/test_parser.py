import pytest

from hnyq.parser import ParseError, parse


def spec(text):
    q, terminated = parse(text)
    assert terminated
    return q.spec()


def test_full_query_becomes_honeycomb_json():
    q, _ = parse(
        "SELECT service.name, COUNT, P99(duration_ms) FROM web "
        "WHERE http.status_code >= 500 AND name STARTS WITH 'GET' "
        "GROUP BY service.name HAVING COUNT > 10 ORDER BY P99(duration_ms) DESC, service.name LIMIT 20 LAST 2h;"
    )
    assert q.dataset == "web"
    assert q.spec() == {
        "calculations": [{"op": "COUNT"}, {"op": "P99", "column": "duration_ms"}],
        "breakdowns": ["service.name"],
        "filters": [
            {"column": "http.status_code", "op": ">=", "value": 500},
            {"column": "name", "op": "starts-with", "value": "GET"},
        ],
        "havings": [{"calculate_op": "COUNT", "op": ">", "value": 10}],
        "orders": [
            {"op": "P99", "column": "duration_ms", "order": "descending"},
            {"column": "service.name", "order": "ascending"},
        ],
        "limit": 20,
        "time_range": 7200,
    }
    # Overview tab layout: group-by columns first, then calculations
    assert q.columns() == ["service.name", "COUNT", "P99(duration_ms)"]


def test_filter_operators_and_values():
    s = spec(
        "select count where a != 1.5 and b exists and c does not exist and d in ('x', 'it''s') "
        "and e not in (1, 2) and f contains 'z' and g does not end with 'q' and h = true;"
    )
    assert s["filters"] == [
        {"column": "a", "op": "!=", "value": 1.5},
        {"column": "b", "op": "exists"},
        {"column": "c", "op": "does-not-exist"},
        {"column": "d", "op": "in", "value": ["x", "it's"]},
        {"column": "e", "op": "not-in", "value": [1, 2]},
        {"column": "f", "op": "contains", "value": "z"},
        {"column": "g", "op": "does-not-end-with", "value": "q"},
        {"column": "h", "op": "=", "value": True},
    ]
    assert "filter_combination" not in s


def test_or_combination_and_mixing_rejected():
    assert spec("SELECT COUNT WHERE a = 1 OR b = 2;")["filter_combination"] == "OR"
    with pytest.raises(ParseError, match="can't mix AND and OR"):
        parse("SELECT COUNT WHERE a = 1 OR b = 2 AND c = 3;")


def test_implicit_count_and_bare_ops():
    assert spec("SELECT service.name GROUP BY service.name;")["calculations"] == [{"op": "COUNT"}]
    assert spec("SELECT COUNT(*), COUNT(), CONCURRENCY, COUNT_DISTINCT(user.id);")["calculations"] == [
        {"op": "COUNT"},
        {"op": "CONCURRENCY"},
        {"op": "COUNT_DISTINCT", "column": "user.id"},
    ]


def test_heatmap_is_sent_but_has_no_table_column():
    q, _ = parse("SELECT HEATMAP(duration_ms), COUNT;")
    assert q.spec()["calculations"][0] == {"op": "HEATMAP", "column": "duration_ms"}
    assert q.columns() == ["COUNT"]


def test_quoted_identifiers_and_dotted_names():
    s = spec("SELECT AVG(`my col`) GROUP BY `weird name`, a.b-c WHERE \"x y\" = 1;")
    assert s["calculations"] == [{"op": "AVG", "column": "my col"}]
    assert s["breakdowns"] == ["weird name", "a.b-c"]
    assert s["filters"][0]["column"] == "x y"


def test_time_clauses():
    assert spec("SELECT COUNT LAST 90s;")["time_range"] == 90
    assert spec("SELECT COUNT LAST 7d;")["time_range"] == 604800
    s = spec("SELECT COUNT SINCE '2026-12-01T00:00:00Z' UNTIL 2026-12-01T01:00:00Z;")
    assert (s["start_time"], s["end_time"]) == (1796083200, 1796086800)
    s = spec("SELECT COUNT SINCE 2026-12-01 LAST 1h;")
    assert (s["start_time"], s["time_range"]) == (1796083200, 3600)
    with pytest.raises(ParseError, match="at most two"):
        parse("SELECT COUNT SINCE 2026-12-01 UNTIL 2026-12-02 LAST 1h;")


def test_clauses_accepted_in_any_order():
    assert spec("SELECT COUNT LAST 1h LIMIT 5 GROUP BY a WHERE b = 1 FROM ds;") == spec(
        "SELECT COUNT FROM ds WHERE b = 1 GROUP BY a LIMIT 5 LAST 1h;"
    )


def test_unterminated_statement_is_reported():
    _, terminated = parse("SELECT COUNT")
    assert not terminated


@pytest.mark.parametrize(
    "text, message, caret_at",
    [
        ("SELECT P99 FROM x;", "P99 needs a column", "FROM"),
        ("SELECT CONCURRENCY(x);", "takes no column", "x"),
        ("SELECT a;", "selected but not in GROUP BY", "a"),
        ("SELECT COUNT WHERE a = foo;", "quote strings", "foo"),
        ("SELECT COUNT WHERE a;", "expected an operator", ";"),
        ("SELECT COUNT HAVING P99(x) > 1;", "must also appear in SELECT", "P99"),
        ("SELECT COUNT HAVING COUNT > 'x';", "compares against a number", "'x'"),
        ("SELECT COUNT ORDER BY a;", "must also appear in GROUP BY", "a"),
        ("SELECT COUNT LIMIT 0;", "1 to 10000", "0"),
        ("SELECT COUNT LAST soon;", "duration", "soon"),
        ("SELECT COUNT WHERE a = 1 WHERE b = 2;", "duplicate WHERE", "WHERE"),
        ("SELECT COUNT; SELECT COUNT;", "after ';'", "SELECT"),
        ("SELECT COUNT GROUP BY ;", "expected a column name", ";"),
        ("COUNT;", "must start with SELECT", "COUNT"),
        ("SELECT COUNT WHERE a = 'oops;", "unterminated", "'oops;"),
    ],
)
def test_errors_point_at_the_problem(text, message, caret_at):
    with pytest.raises(ParseError) as e:
        parse(text)
    assert message in e.value.message
    assert text[e.value.start : e.value.end] == caret_at
