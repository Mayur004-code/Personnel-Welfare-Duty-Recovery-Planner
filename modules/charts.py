"""Matplotlib chart builders shared by the screens and PDF reports.

Figures are built without pyplot, so they work both embedded in Tk and off-screen.
Each builder returns None when there is nothing to plot, and callers show an empty
state. Each figure carries ``hover_points`` that the UI uses for its tooltip.

Colours were checked with a CVD validator: three categorical slots pass all-pairs.
The third slot is below 3:1 contrast, so charts using it have direct labels and a
data table beside them. Lines also differ by marker shape, so colour is never the
only cue.
"""
from __future__ import annotations

from dataclasses import dataclass

from matplotlib.figure import Figure

SURFACE = "#ffffff"
SERIES_1 = "#2a78d6"
SERIES_2 = "#eb6834"
SERIES_3 = "#1baf7a"
INK = "#0b0b0b"
INK_SECONDARY = "#52514e"
INK_MUTED = "#6e6c66"
GRID = "#e1e0d9"
BASELINE = "#c3c2b7"
THRESHOLD = "#d03b3b"
FONT = ["Segoe UI", "DejaVu Sans"]


@dataclass(frozen=True)
class HoverPoint:
    x: float
    y: float
    text: str


def _figure(width: float, height: float) -> tuple[Figure, object]:
    fig = Figure(figsize=(width, height), dpi=100, facecolor=SURFACE, layout="constrained")
    ax = fig.add_subplot(111)
    ax.set_facecolor(SURFACE)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(BASELINE)
    ax.tick_params(axis="both", length=0, colors=INK_MUTED, labelsize=8.5, labelfontfamily=FONT)
    return fig, ax


def _axis_label(ax, text: str) -> None:
    ax.set_ylabel(text, color=INK_SECONDARY, fontsize=8.5, fontfamily=FONT)


def _set_week_ticks(ax, labels: list[str]) -> None:
    positions = list(range(len(labels)))
    step = max(1, len(labels) // 7)
    shown = positions[::step]
    ax.set_xticks(shown)
    ax.set_xticklabels([labels[i] for i in shown])
    ax.set_xlim(-0.6, len(labels) - 0.4)


def _legend(ax, ncol: int) -> None:
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=ncol, frameon=False,
              prop={"family": FONT, "size": 8.5}, labelcolor=INK_SECONDARY,
              handlelength=1.6, borderaxespad=0.2, columnspacing=1.2)


def weekly_hours_chart(rows: list[dict], width: float = 5.4, height: float = 2.7) -> Figure | None:
    if not rows or not any(row["hours"] for row in rows):
        return None
    fig, ax = _figure(width, height)
    labels = [row["label"] for row in rows]
    positions = list(range(len(rows)))
    ax.bar(positions, [row["hours"] for row in rows], width=0.55, color=SERIES_1, edgecolor=SURFACE, linewidth=2)
    _set_week_ticks(ax, labels)
    _axis_label(ax, "Duty hours")
    fig.hover_points = [HoverPoint(i, row["hours"], f"Week of {row['label']}\n{row['hours']:.1f} duty hours")
                        for i, row in enumerate(rows)]
    return fig


def rest_distribution_chart(rest_minutes: list[int], threshold_hours: float | None = None,
                            width: float = 5.4, height: float = 2.7) -> Figure | None:
    if not rest_minutes:
        return None
    fig, ax = _figure(width, height)
    hours = [value / 60 for value in rest_minutes]
    bin_width = 2
    top = int(min(max(hours), 72) // bin_width + 1) * bin_width
    edges = list(range(0, top + bin_width, bin_width))
    counts, _, _ = ax.hist(hours, bins=edges, color=SERIES_1, edgecolor=SURFACE, linewidth=2)
    ax.set_xlabel("Rest between duties (hours)", color=INK_SECONDARY, fontsize=8.5, fontfamily=FONT)
    _axis_label(ax, "Rest intervals")
    ax.yaxis.get_major_locator().set_params(integer=True)
    if threshold_hours is not None:
        ax.axvline(threshold_hours, color=THRESHOLD, linewidth=1.5)
        ax.text(threshold_hours, 1.01, f" Threshold {threshold_hours:g} h", color=INK_SECONDARY,
                fontsize=8, fontfamily=FONT, transform=ax.get_xaxis_transform(), va="bottom")
    fig.hover_points = [
        HoverPoint(edges[i] + bin_width / 2, counts[i],
                   f"{edges[i]}-{edges[i + 1]} hours\n{int(counts[i])} interval(s)")
        for i in range(len(counts)) if counts[i]
    ]
    return fig


def _trend_lines(rows: list[dict], series: list[tuple[str, str, str, str]], y_label: str,
                 width: float, height: float) -> Figure | None:
    if not rows or not any(row.get(series[0][0]) is not None for row in rows):
        return None
    fig, ax = _figure(width, height)
    labels = [row["label"] for row in rows]
    hover = []
    for key, name, colour, marker in series:
        points = [(i, row[key]) for i, row in enumerate(rows) if row.get(key) is not None]
        ax.plot([p[0] for p in points], [p[1] for p in points], color=colour, linewidth=2, marker=marker,
                markersize=6, markeredgecolor=SURFACE, markeredgewidth=1, label=name)
        hover += [HoverPoint(x, y, f"Week of {labels[x]}\n{name}: {y:.1f}") for x, y in points]
    _set_week_ticks(ax, labels)
    ax.set_ylim(0.8, 5.2)
    ax.set_yticks([1, 2, 3, 4, 5])
    _axis_label(ax, y_label)
    _legend(ax, ncol=len(series))
    fig.hover_points = hover
    return fig


def wellbeing_trend_chart(rows: list[dict], width: float = 5.4, height: float = 2.7) -> Figure | None:
    return _trend_lines(
        rows,
        [("wellbeing", "Overall wellbeing", SERIES_1, "o"),
         ("sleep", "Sleep quality", SERIES_2, "s"),
         ("energy", "Energy", SERIES_3, "^")],
        "Mean rating (5 = best)", width, height,
    )


def fatigue_stress_chart(rows: list[dict], width: float = 5.4, height: float = 2.7) -> Figure | None:
    return _trend_lines(
        rows,
        [("fatigue", "Fatigue", SERIES_1, "o"), ("stress", "Stress", SERIES_2, "s")],
        "Mean rating (5 = highest)", width, height,
    )


def source_chart(rows: list[dict], width: float = 5.4, height: float = 2.7) -> Figure | None:
    if not rows or not any(row["online"] or row["paper"] for row in rows):
        return None
    fig, ax = _figure(width, height)
    positions = list(range(len(rows)))
    online = [row["online"] for row in rows]
    paper = [row["paper"] for row in rows]
    ax.bar(positions, online, width=0.55, color=SERIES_1, edgecolor=SURFACE, linewidth=2, label="Google Form")
    ax.bar(positions, paper, width=0.55, bottom=online, color=SERIES_2, edgecolor=SURFACE, linewidth=2, label="Paper")
    _set_week_ticks(ax, [row["label"] for row in rows])
    ax.yaxis.get_major_locator().set_params(integer=True)
    _axis_label(ax, "Responses")
    _legend(ax, ncol=2)
    fig.hover_points = [
        HoverPoint(i, row["online"] + row["paper"],
                   f"Week of {row['label']}\nGoogle Form: {row['online']}\nPaper: {row['paper']}")
        for i, row in enumerate(rows)
    ]
    return fig
