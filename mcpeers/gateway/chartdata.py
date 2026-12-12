from __future__ import annotations

import datetime as dt
from typing import Any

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
