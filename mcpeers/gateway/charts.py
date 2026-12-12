from __future__ import annotations

import datetime as dt
import io
import os
import tempfile
from typing import Any

os.environ.setdefault("MPLCONFIGDIR", tempfile.gettempdir())

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.pyplot as plt

VIOLET, NIGHT, GREY, GREEN, RED, BG = "#6439ff", "#06083f", "#5b5c8c", "#0f9d6e", "#d93025", "#f7f7f7"
MAX_POINTS = 400
MAX_METRICS = 4
MAX_LINES = 4


def _text(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def clean(spec: Any) -> dict[str, Any] | None:
    if not isinstance(spec, dict) or not isinstance(spec.get("serie"), dict):
        return None
    points = []
    for item in (spec["serie"].get("puntos") or [])[:MAX_POINTS]:
        try:
            day, value = dt.date.fromisoformat(str(item[0])[:10]), _float(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        if value is not None:
            points.append((day, value))
    if len(points) < 2:
        return None
    lines = [(_text(x.get("nombre"), 40), _float(x.get("valor"))) for x in (spec.get("lineas") or [])[:MAX_LINES]
             if isinstance(x, dict)]
    metrics = [(_text(x.get("titulo"), 30), _text(x.get("valor"), 24)) for x in (spec.get("metricas") or [])[:MAX_METRICS]
               if isinstance(x, dict)]
    return {"titulo": _text(spec.get("titulo"), 80), "subtitulo": _text(spec.get("subtitulo"), 100),
            "asset": _text(spec["serie"].get("nombre"), 20), "points": sorted(points),
            "lines": [(n, v) for n, v in lines if v is not None], "entry": _float(spec.get("compra")), "metrics": metrics}


def render(spec: Any) -> bytes | None:
    data = clean(spec)
    if data is None:
        return None
    fig = plt.figure(figsize=(10, 5.6), dpi=110, facecolor="white")
    try:
        fig.text(0.05, 0.945, data["titulo"], fontsize=17, fontweight="bold", color=NIGHT, va="top")
        fig.text(0.05, 0.895, data["subtitulo"], fontsize=10.5, color=GREY, va="top")
        count = len(data["metrics"])
        for i, (title, value) in enumerate(data["metrics"]):
            x = 0.05 + i * (0.9 / max(count, 1))
            fig.text(x, 0.80, title, fontsize=9.5, color=GREY, va="top")
            tone = RED if value.startswith("-") else GREEN if value.startswith("+") else NIGHT
            fig.text(x, 0.765, value, fontsize=16, fontweight="bold", color=tone, va="top")
        ax = fig.add_axes((0.07, 0.10, 0.88, 0.54), facecolor=BG)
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
        ax.tick_params(colors=GREY, labelsize=9)
        ax.grid(axis="y", color="white", linewidth=1.2)
        ax.set_axisbelow(True)
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
        if len(data["lines"]) or data["entry"]:
            ax.legend(loc="upper left", fontsize=9, frameon=False, labelcolor=GREY)
        fig.text(0.95, 0.02, "IOL Gateway · informativo, no es asesoramiento financiero", fontsize=7.5, color=GREY,
                 ha="right")
        buffer = io.BytesIO()
        fig.savefig(buffer, format="png", facecolor="white")
        return buffer.getvalue()
    finally:
        plt.close(fig)
