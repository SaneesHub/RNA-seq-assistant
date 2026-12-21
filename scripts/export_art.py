"""Light, offline print views of UI-5 traces. No browser or external rendering service."""

from dataclasses import dataclass
from html import unescape
from io import BytesIO
from textwrap import shorten
from threading import RLock
from typing import Any

import matplotlib as mpl
import numpy as np
from figures import PLOTS, TITLES
from findings import Findings
from guide import Guide
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator

INK = "#133144"
MUTED = "#496473"
TEAL = "#006c63"
LINE = "#dbe6eb"
RENDER_LOCK = RLock()
STYLE: dict[Any, Any] = {
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "text.color": INK,
    "text.parse_math": False,
    "axes.labelcolor": INK,
    "axes.edgecolor": LINE,
    "axes.spines.right": False,
    "axes.spines.top": False,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "pdf.fonttype": 42,
    "svg.fonttype": "path",
    "svg.hashsalt": "ui6",
}


@dataclass
class Artwork:
    title: str
    caption: str
    png: bytes = b""
    svg: bytes = b""


def labels(items: Any) -> list[str]:
    return [
        shorten(unescape(str(s)), width=35, placeholder="…")
        if len(str(s)) > 35 and " " in str(s)
        else unescape(str(s))[:35]
        for s in items
    ]


def draw(name: str, plot: Any, title: str, comparison: str) -> Figure:
    """Map the same Plotly coordinates, masks, series and cutoffs to print."""
    fig = Figure(figsize=(10.5, 5.85), facecolor="white", layout="constrained")
    fig.suptitle(title, fontsize=16, weight="bold")
    ax = fig.subplots()
    ax.set_title(comparison, fontsize=10, color=MUTED, pad=14)
    ax.set_axisbelow(True)
    ax.grid(color=LINE, alpha=0.72, linewidth=0.7)
    ax.set_xlabel(plot.layout.xaxis.title.text or "")
    ax.set_ylabel(plot.layout.yaxis.title.text or "")
    series = plot.data
    first = series[0]
    if name == "counts":
        bars = ax.barh(first.y, first.x, color=list(first.marker.color), height=0.64)
        ax.bar_label(bars, labels=list(first.text), padding=5)
        ax.set_xticks(plot.layout.xaxis.tickvals, plot.layout.xaxis.ticktext)
        ax.set_xlim(*plot.layout.xaxis.range)
        ax.invert_yaxis()
    elif name == "flow":
        ax.set_axis_off()
        ax.set_xlim(*plot.layout.xaxis.range)
        ax.set_ylim(*plot.layout.yaxis.range)
        for trace in series:
            ax.plot(trace.x, trace.y, color=MUTED, lw=1.4)
        for item in plot.layout.annotations:
            label = item.text.replace("<br>", "\n").replace("<b>", "").replace("</b>", "")
            ax.text(
                item.x,
                item.y,
                label,
                color="white",
                ha="center",
                va="center",
                weight="bold",
                fontsize=12,
                linespacing=1.5,
                bbox=dict(boxstyle="round,pad=.65", fc=item.bgcolor, ec="none"),
            )
    elif name == "qc":
        names = list(dict.fromkeys(x for trace in series for x in trace.x))
        width = 0.76 / len(series)
        for i, trace in enumerate(series):
            x = [names.index(sample) + (i - (len(series) - 1) / 2) * width for sample in trace.x]
            bars = ax.bar(x, trace.y, width=width, color=trace.marker.color, label=trace.name)
            if len(names) <= 20:
                ax.bar_label(bars, padding=3)
        idx = list(range(0, len(names), max(1, (len(names) + 14) // 15)))
        ax.set_xticks(idx, labels([names[i] for i in idx]), rotation=30, ha="right")
        ax.set_ylim(0, 1.3 * max(1, max(max(v.y) for v in series)))
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
        ax.legend(frameon=False, ncols=2, loc="upper right")
    elif name == "heat":
        matrix = np.asarray(first.z)
        ax.grid(False)
        image = ax.imshow(matrix, cmap="RdBu_r", vmin=first.zmin, vmax=first.zmax, aspect="auto")
        ax.set_yticks(range(len(first.y)), labels(first.y), fontsize=8)
        step = max(1, (len(first.x) + 14) // 15)
        ax.set_xticks(
            range(0, len(first.x), step),
            labels(first.x[::step]),
            rotation=30,
            ha="right",
            fontsize=9,
        )
        fig.colorbar(image, ax=ax, label="z", shrink=0.94)
    else:
        symbols = {
            "circle": "o",
            "diamond": "D",
            "triangle-up": "^",
            "triangle-down": "v",
            "circle-open": "o",
        }
        for trace in series:
            marker = trace.marker
            small = name == "volcano" and marker.size == 4
            ax.scatter(
                trace.x,
                trace.y,
                s=7 if small else 52,
                marker=symbols[marker.symbol],
                color=marker.color,
                facecolors="none" if marker.symbol == "circle-open" else marker.color,
                alpha=0.42 if small else 1,
                label=trace.name,
            )
            if name == "pca":
                for x, y, label, pos in zip(
                    trace.x, trace.y, labels(trace.text), trace.textposition, strict=True
                ):
                    dx = 6 if "right" in pos else -6
                    dy = 6 if "top" in pos else -6
                    ax.annotate(
                        label,
                        (x, y),
                        xytext=(dx, dy),
                        textcoords="offset points",
                        fontsize=9,
                        ha="left" if dx > 0 else "right",
                        va="bottom" if dy > 0 else "top",
                    )
        for shape in plot.layout.shapes:
            if shape.xref == "x":
                ax.axvline(shape.x0, color=MUTED, lw=1, ls=":")
            else:
                ax.axhline(shape.y0, color=MUTED, lw=1, ls=":")
        if name == "pca":
            ax.set_aspect("equal", adjustable="datalim")
            ax.margins(0.26)
        if name == "dot":
            ax.set_yticks(plot.layout.yaxis.tickvals, labels(plot.layout.yaxis.ticktext))
            ax.invert_yaxis()
        ax.legend(frameon=False, ncols=3, loc="lower center", bbox_to_anchor=(0.5, -0.24))
    return fig


def artworks(f: Findings, g: Guide, svg: bool) -> dict[str, Artwork]:
    output = {}
    case, control = f.groups
    comparison = (
        case + g.t(" относительно ", " compared with ") + control
        if case and control
        else f.q.contrast
    )
    with RENDER_LOCK, mpl.rc_context(STYLE):
        for name, builder in PLOTS.items():
            plot, why = builder(f, g)
            if name == "dot":
                why = why.split(" Наведите")[0].split(" Hover")[0]
            art = Artwork(g.label(TITLES, name), why)
            output[name] = art
            if plot is None:
                continue
            fig = draw(name, plot, art.title, comparison[:90])
            png = BytesIO()
            fig.savefig(png, format="png", dpi=165, bbox_inches="tight", pad_inches=0.22)
            art.png = png.getvalue()
            if svg:
                vector = BytesIO()
                fig.savefig(
                    vector,
                    format="svg",
                    metadata={"Date": None},
                    bbox_inches="tight",
                    pad_inches=0.22,
                )
                art.svg = vector.getvalue()
            fig.clear()
    return output
