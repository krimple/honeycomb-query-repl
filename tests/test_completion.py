import pytest
from prompt_toolkit.document import Document

from hnyq.client import Client
from hnyq.completion import QueryCompleter
from fake_honeycomb import FakeHoneycomb
from hnyq.schema import Schema


@pytest.fixture(scope="module")
def completer():
    server = FakeHoneycomb()
    yield QueryCompleter(Schema(Client("key", server.url)), lambda: "web")
    server.close()


def complete(completer, text, after=""):
    doc = Document(text + after, cursor_position=len(text))
    return [c.text for c in completer.get_completions(doc, None)]


def test_select_offers_operations_then_columns(completer):
    assert complete(completer, "SELECT ")[:3] == ["COUNT", "COUNT_DISTINCT(", "SUM("]
    assert complete(completer, "select p9") == ["P90(", "P95(", "P99(", "P999("]


def test_column_choices_follow_the_operation(completer):
    # numeric ops only offer numeric columns; calculated fields (type unknown) are included
    assert complete(completer, "SELECT P99(") == ["duration_ms)", "http.status_code)", "is_error)"]
    assert complete(completer, "SELECT COUNT_DISTINCT(") == [
        "duration_ms)", "http.status_code)", "is_error)", "name)", "service.name)",
    ]  # fmt: skip
    assert complete(completer, "SELECT AVG(dur") == ["duration_ms)"]
    assert "secret)" not in complete(completer, "SELECT COUNT_DISTINCT(")  # hidden column


def test_clause_keywords_follow_sql_order(completer):
    assert complete(completer, "SELECT COUNT ")[:3] == ["FROM ", "WHERE ", "GROUP BY "]
    assert complete(completer, "SELECT COUNT WHERE a = 1 ")[:2] == ["AND ", "OR "]
    after_group = complete(completer, "SELECT COUNT GROUP BY a ")
    assert "WHERE " not in after_group and after_group[:2] == ["HAVING ", "ORDER BY "]
    assert complete(completer, "SELECT COUNT GROUP BY a ORDER BY COUNT ")[:2] == ["DESC ", "ASC "]
    assert complete(completer, "SELECT COUNT GR") == ["GROUP BY "]


def test_multi_word_keywords_complete_word_by_word(completer):
    assert complete(completer, "SELECT COUNT GROUP ") == ["BY "]
    assert complete(completer, "SELECT COUNT WHERE a DOES NOT ") == ["CONTAIN ", "START WITH ", "END WITH ", "EXIST "]


def test_where_group_having_order_use_the_right_vocabulary(completer):
    assert "service.name " in complete(completer, "SELECT COUNT WHERE ")  # space: an operator follows
    assert complete(completer, "SELECT COUNT WHERE name ")[:3] == ["= ", "!= ", "> "]
    assert "service.name" in complete(completer, "SELECT COUNT GROUP BY ")
    # HAVING / ORDER BY offer exactly what SELECT / GROUP BY produced
    q = "SELECT COUNT, P99(duration_ms) GROUP BY service.name "
    assert complete(completer, q + "HAVING ") == ["COUNT ", "P99(duration_ms) "]
    assert complete(completer, q + "ORDER BY ") == ["COUNT", "P99(duration_ms)", "service.name"]


def test_dataset_columns_come_from_from_clause_even_after_the_cursor(completer):
    assert complete(completer, "SELECT COUNT_DISTINCT(", after=") FROM worker-jobs;") == ["job.kind)"]


def test_all_datasets_default_completes_the_union_of_columns():
    server = FakeHoneycomb()
    all_cols = QueryCompleter(Schema(Client("key", server.url)), lambda: "__all__")
    try:
        assert complete(all_cols, "SELECT COUNT_DISTINCT(") == [
            "duration_ms)", "http.status_code)", "is_error)", "job.kind)", "name)", "service.name)",
        ]  # fmt: skip
        assert complete(all_cols, "SELECT COUNT FROM ")[:1] == ["__all__ "]
    finally:
        server.close()


def test_dataset_names_after_from(completer):
    assert complete(completer, "SELECT COUNT FROM w") == ["web ", "worker-jobs "]
    assert complete(completer, "SELECT COUNT FROM wor") == ["worker-jobs "]


def test_nothing_inside_strings_and_after_a_finished_statement(completer):
    assert complete(completer, "SELECT COUNT WHERE name = 'GR") == []
    assert complete(completer, "SELECT COUNT; SEL") == ["SELECT "]


def test_meta_commands(completer):
    assert complete(completer, "\\u") == ["\\use"]
    assert complete(completer, "\\use wo") == ["worker-jobs"]
