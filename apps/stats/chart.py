"""Säulendiagramm der Anfragen als serverseitig berechnetes SVG.

Kein JavaScript und keine Bibliothek: Die Geometrie entsteht hier, das Template
zeichnet nur. So bleibt die CSP des Portals strikt. Jede Säule trägt einen
`<title>` als Tooltip, die Tabelle unter dem Diagramm ist die Textfassung.
"""

from dataclasses import dataclass, field
from typing import Any

WIDTH = 720
HEIGHT = 240
_LEFT = 52
_RIGHT = 8
_TOP = 20
_BOTTOM = 28
_MAX_BAR = 24
_GAP = 2
_RADIUS = 4
_MAX_X_LABELS = 8
_TICKS = 4


@dataclass(frozen=True)
class Bar:
    x: float
    width: float
    slot_x: float
    slot_width: float
    path: str
    tooltip: str
    value: int
    top: bool = False


@dataclass(frozen=True)
class Tick:
    y: float
    label: str


@dataclass(frozen=True)
class XLabel:
    x: float
    label: str


@dataclass
class Chart:
    width: int = WIDTH
    height: int = HEIGHT
    left: int = _LEFT
    right: int = WIDTH - _RIGHT
    baseline: int = HEIGHT - _BOTTOM
    bars: list[Bar] = field(default_factory=list)
    ticks: list[Tick] = field(default_factory=list)
    x_labels: list[XLabel] = field(default_factory=list)
    peak: XLabel | None = None
    peak_y: float = 0


def format_number(value: int) -> str:
    """Ganze Zahl mit deutschem Tausenderpunkt."""
    return f"{value:,}".replace(",", ".")


def nice_max(value: int) -> int:
    """Achsenmaximum: vier gleiche Stufen zu 1, 2 oder 5 mal 10^n, mindestens `value`."""
    if value <= 0:
        return _TICKS
    magnitude = 1
    while True:
        for step in (1, 2, 5):
            candidate = step * magnitude * _TICKS
            if candidate >= value:
                return candidate
        magnitude *= 10


def _column(x: float, width: float, top: float, bottom: float) -> str:
    """Säule mit gerundetem Kopf und eckigem Fuß an der Grundlinie."""
    r = min(_RADIUS, width / 2, bottom - top)
    return (
        f"M{x:.1f},{bottom:.1f}V{top + r:.1f}"
        f"Q{x:.1f},{top:.1f} {x + r:.1f},{top:.1f}"
        f"H{x + width - r:.1f}"
        f"Q{x + width:.1f},{top:.1f} {x + width:.1f},{top + r:.1f}"
        f"V{bottom:.1f}Z"
    )


def build_chart(rows: list[dict[str, Any]]) -> Chart | None:
    """Berechnet Säulen, Achsen und Beschriftung. `None` ohne Daten."""
    if not rows or not any(int(r["requests"]) for r in rows):
        return None
    chart = Chart()
    top_value = nice_max(max(int(r["requests"]) for r in rows))
    plot_height = chart.baseline - _TOP
    slot = (chart.right - chart.left) / len(rows)
    bar_width = max(1.0, min(_MAX_BAR, slot - _GAP))
    every = -(-len(rows) // _MAX_X_LABELS)  # aufrunden

    for i in range(_TICKS + 1):
        value = top_value * i // _TICKS
        chart.ticks.append(
            Tick(chart.baseline - plot_height * value / top_value, format_number(value))
        )

    peak_index = max(range(len(rows)), key=lambda i: int(rows[i]["requests"]))
    for i, row in enumerate(rows):
        value = int(row["requests"])
        slot_x = chart.left + i * slot
        x = slot_x + (slot - bar_width) / 2
        top = chart.baseline - plot_height * value / top_value
        path = _column(x, bar_width, top, chart.baseline) if value else ""
        tooltip = f"{row['label']}: {format_number(value)} Anfragen"
        chart.bars.append(Bar(x, bar_width, slot_x, slot, path, tooltip, value, i == peak_index))
        if i % every == 0:
            chart.x_labels.append(XLabel(slot_x + slot / 2, str(row.get("tick", row["label"]))))
        if i == peak_index:
            chart.peak = XLabel(x + bar_width / 2, format_number(value))
            chart.peak_y = top - 6
    return chart
