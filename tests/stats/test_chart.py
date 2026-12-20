"""Säulendiagramm und Trennung von Seiten und Dateien."""

from datetime import UTC, datetime
from typing import Any

import pytest

from apps.stats import services
from apps.stats.chart import build_chart, format_number, nice_max


@pytest.mark.parametrize(
    ("path", "page"),
    [
        ("/", True),
        ("/ueber-uns/", True),
        ("/ueber-uns", True),
        ("/kontakt.html", True),
        ("/ALT.HTM", True),
        ("/kontakt.html?x=1#a", True),
        ("/style.css", False),
        ("/img/logo.png", False),
        ("/favicon.ico", False),
        ("/.env", False),
        ("/wp-login.php", False),
        ("/v1.2/", True),
    ],
)
def test_is_page(path: str, page: bool) -> None:
    assert services.is_page(path) is page


def test_split_keeps_ten_each_and_cuts_long_paths() -> None:
    rows: list[dict[str, Any]] = [{"path": "/" + "a" * 300, "hits": 3}]
    rows += [{"path": f"/f{i}.js", "hits": 2} for i in range(15)]
    rows += [{"path": None, "hits": 9}, {"hits": 1}]
    pages, files = services._split_paths(rows)
    assert len(pages) == 1
    assert len(pages[0]["path"]) == 200
    assert len(files) == 10


@pytest.mark.parametrize(
    ("value", "top"), [(0, 4), (1, 4), (4, 4), (5, 8), (30, 40), (199, 200), (1234, 2000)]
)
def test_nice_max(value: int, top: int) -> None:
    assert nice_max(value) == top


def test_format_number() -> None:
    assert format_number(1234567) == "1.234.567"
    assert format_number(12) == "12"


def test_no_chart_without_requests() -> None:
    assert build_chart([]) is None
    assert build_chart([{"label": "a", "requests": 0}]) is None


def test_chart_geometry() -> None:
    rows = [
        {"label": f"{i:02d}.12.", "tick": f"{i:02d}.12.", "requests": v}
        for i, v in enumerate([0, 10, 30, 5], start=1)
    ]
    chart = build_chart(rows)
    assert chart is not None
    assert [b.value for b in chart.bars] == [0, 10, 30, 5]
    assert chart.bars[0].path == ""
    assert all(b.path.startswith("M") for b in chart.bars[1:])
    assert all(b.width <= 24 for b in chart.bars)
    assert chart.bars[2].tooltip == "03.12.: 30 Anfragen"
    assert [t.label for t in chart.ticks] == ["0", "10", "20", "30", "40"]
    assert chart.ticks[0].y == chart.baseline
    assert chart.peak is not None
    assert chart.peak.label == "30"
    # Säulen bleiben innerhalb der Zeichenfläche und überlappen nicht
    for left, right in zip(chart.bars, chart.bars[1:], strict=False):
        assert left.x + left.width + 2 <= right.x
    assert chart.bars[-1].x + chart.bars[-1].width <= chart.right


def test_x_labels_are_thinned() -> None:
    rows = [{"label": str(i), "requests": 1} for i in range(31)]
    chart = build_chart(rows)
    assert chart is not None
    assert len(chart.x_labels) <= 8


def test_rows_outside_window_and_naive_times(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(services, "_now", lambda: datetime(2026, 12, 2, 9, 30, tzinfo=UTC))
    rows = [
        {"hour": "2026-12-02T09:00:00", "requests": 4},
        {"hour": "2020-01-01T00:00:00Z", "requests": 99},
        {"hour": "2026-12-02T08:00:00+01:00", "requests": 1},
    ]
    result = {r["label"]: r["requests"] for r in services._bucket(rows, 24)}
    assert result["02.12. 09:00"] == 4
    assert result["02.12. 07:00"] == 1
    assert sum(result.values()) == 5


def test_thirty_days_fit_into_31_columns(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(services, "_now", lambda: datetime(2026, 12, 20, 23, 0, tzinfo=UTC))
    rows = services._bucket([], 720)
    assert len(rows) == 31
    assert rows[-1]["label"] == "20.12."
