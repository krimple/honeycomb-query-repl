import json
from datetime import datetime
from pathlib import Path

from hnyq.heatmap import build_grid, render_all
from hnyq.parser import parse

# Real HEATMAP(duration_ms) result (every 16th slice of a 2h query, 15s slices).
RESULT = json.loads((Path(__file__).parent / "fixtures" / "heatmap_result.json").read_text())
QUERY = parse("SELECT HEATMAP(duration_ms) FROM x LAST 2h;")[0]


def points():
    return [(datetime.fromisoformat(p["time"].replace("Z", "+00:00")), p["data"]["HEATMAP(duration_ms)"]) for p in RESULT["data"]["series"]]


def test_every_event_lands_in_the_grid_at_the_right_height():
    pts = points()
    grid = build_grid(pts, max_cols=40, max_rows=100)  # enough rows: one per bucket
    assert grid.events == sum(sum(h["counts"]) for _, h in pts)
    # the highest non-empty bucket across slices sets the top row: floor(max_value / step)
    top = max(int(h["max_value"] // h["step_size"]) for _, h in pts)
    assert grid.row_floors[0] == top * 8192 and len(grid.cells) == top + 1
    # all-bucket-0 slices put their events in the bottom row
    assert grid.row_floors[-1] == 0 and sum(grid.cells[-1]) > 0.9 * grid.events


def test_columns_follow_time_and_squeeze_to_width():
    wide = build_grid(points(), max_cols=1000)
    assert len(wide.cells[0]) == 30  # one column per slice (these are 240s apart)
    narrow = build_grid(points(), max_cols=20)
    assert len(narrow.cells[0]) == 20 and narrow.events == wide.events


def test_render_has_axes_and_no_table_noise():
    text = "\n".join(render_all(QUERY, RESULT))
    assert text.startswith("HEATMAP(duration_ms)")
    assert "02:31" in text and "events" in text and "└" in text
    assert "\x1b" not in text
    assert "\x1b[48;5;" in "\n".join(render_all(QUERY, RESULT, color=True))


def test_missing_series_is_reported():
    assert "no heatmap data" in render_all(QUERY, {"data": {"series": []}})[0]
