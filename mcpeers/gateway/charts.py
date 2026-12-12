from __future__ import annotations

import io
import os
import tempfile
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLCONFIGDIR", tempfile.gettempdir())

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib import font_manager

from mcpeers.gateway.chartdata import clean

WEB = Path(__file__).resolve().parent / "web"
for font in sorted((WEB / "fonts").glob("Barlow-*.ttf")):
    font_manager.fontManager.addfont(str(font))
FAMILY = "Barlow"
LOGO = WEB / "logo-iol.png"

VIOLET, NIGHT, GREY, MINT, GREEN, RED, BG = ("#6439ff", "#06083f", "#5b5c8c", "#03f2ab", "#02a572", "#d93025",
                                             "#f7f7f7")


def render(spec: Any) -> bytes | None:
    data = clean(spec)
    if data is None:
        return None
    fig = plt.figure(figsize=(10, 5.6), dpi=110, facecolor="white")
    try:
        with plt.rc_context({"font.family": FAMILY}):
            return _draw(fig, data)
    finally:
        plt.close(fig)


def _draw(fig: Any, data: dict[str, Any]) -> bytes:
    if LOGO.exists():
        logo = fig.add_axes((0.76, 0.885, 0.19, 0.082))
        logo.imshow(plt.imread(str(LOGO)))
        logo.axis("off")
    fig.text(0.05, 0.945, data["titulo"], fontsize=21, fontweight="bold", color=NIGHT, va="top")
    fig.add_artist(plt.Rectangle((0.05, 0.858), 0.055, 0.007, transform=fig.transFigure, color=MINT, clip_on=False))
    fig.text(0.05, 0.835, data["subtitulo"], fontsize=12.5, color=GREY, va="top")
    count = len(data["metrics"])
    for i, (title, value) in enumerate(data["metrics"]):
        x = 0.05 + i * (0.9 / max(count, 1))
        fig.text(x, 0.775, title, fontsize=12, color=GREY, va="top")
        tone = RED if value.startswith("-") else GREEN if value.startswith("+") else NIGHT
        fig.text(x, 0.74, value, fontsize=21, fontweight="semibold", color=tone, va="top")
    ax = fig.add_axes((0.07, 0.10, 0.88, 0.52), facecolor=BG)
    days = [d for d, _ in data["points"]]
    values = [v for _, v in data["points"]]
    ax.plot(days, values, color=VIOLET, linewidth=2.4, label=data["asset"])
    ax.fill_between(days, values, min(values), color=VIOLET, alpha=0.08)
    ax.scatter([days[-1]], [values[-1]], color=VIOLET, s=36, zorder=3)
    for (name, level), color in zip(data["lines"], (NIGHT, GREY, GREY, GREY)):
        ax.axhline(level, color=color, linewidth=1.3, linestyle="--", label=name)
    if data["entry"]:
        ax.axhline(data["entry"], color=GREEN, linewidth=1.3, linestyle=":", label="Tu precio de compra")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#d0d0e0")
    ax.tick_params(colors=GREY, labelsize=11)
    ax.grid(axis="y", color="white", linewidth=1.2)
    ax.set_axisbelow(True)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
    if len(data["lines"]) or data["entry"]:
        ax.legend(loc="upper left", fontsize=11, frameon=False, labelcolor=GREY)
    fig.text(0.95, 0.02, "IOL Gateway · informativo, no es asesoramiento financiero", fontsize=9, color=GREY,
             ha="right")
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", facecolor="white")
    return buffer.getvalue()
