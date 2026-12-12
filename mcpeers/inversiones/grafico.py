from __future__ import annotations

import datetime as dt
from typing import Any

from mcpeers.inversiones import signals as sg

WEEKS = 26
MAX_POINTS = 200


def _own_average_weeks(strategy: dict[str, Any]) -> list[int]:
    return [int(c["semanas"]) for c in strategy["condiciones"]
            if c["tipo"] == "media_movil" and str(c.get("activo", "")).upper() == strategy["activo"].upper()
            and c.get("semanas")]


def _history(strategy: dict[str, Any], today: dt.date) -> tuple[str, dict[str, Any]]:
    return sg._history(strategy["activo"], strategy["mercado"], today, max([WEEKS, *_own_average_weeks(strategy)]))


def needed(strategy: dict[str, Any], today: dt.date) -> list[dict[str, Any]]:
    calls = [sg._quote(strategy["activo"], strategy["mercado"]), _history(strategy, today), ("get_portfolio", {})]
    return [{"tool": t, "args": a, "clave": sg.key(t, a)} for t, a in calls]


def _num(x: float, decimals: int = 2) -> str:
    return f"{x:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _signed(x: float) -> str:
    return ("+" if x >= 0 else "-") + _num(abs(x), 1) + " %"


def _thin(points: list[tuple[dt.date, float]]) -> list[tuple[dt.date, float]]:
    if len(points) <= MAX_POINTS:
        return points
    step = -(-len(points) // MAX_POINTS)
    return points[::step][:-1] + [points[-1]]


def build(strategy: dict[str, Any], data: dict[str, Any], today: dt.date) -> dict[str, Any] | None:
    data = sg.normalize(data)
    asset = strategy["activo"]
    bars = sg._bars(data.get(sg.key(*_history(strategy, today))))
    since = today - dt.timedelta(weeks=WEEKS)
    points = _thin([(d, c) for d, c in bars if d >= since])
    if len(points) < 2:
        return None
    metrics, lines, entry = [], [], None
    price = None
    try:
        price, currency, _ = sg.last_price(data.get(sg.key(*sg._quote(asset, strategy["mercado"]))))
        metrics.append({"titulo": "Precio", "valor": f"{currency} {_num(price)}"})
    except (ValueError, KeyError, TypeError):
        currency = "ARS"
    closes = sg.weekly_closes(data.get(sg.key(*_history(strategy, today))), today)
    if len(closes) >= 2:
        metrics.append({"titulo": "Variación semanal", "valor": _signed((closes[-1] / closes[-2] - 1) * 100)})
    for weeks in sorted(set(_own_average_weeks(strategy))):
        if len(closes) >= weeks:
            lines.append({"nombre": f"Media de {weeks} semanas", "valor": round(sum(closes[-weeks:]) / weeks, 4)})
    held = sg.entry_price(data.get(sg.key("get_portfolio", {})), asset)
    if held and price:
        entry = held
        metrics.append({"titulo": "Ganancia desde tu compra", "valor": _signed((price / held - 1) * 100)})
    return {"titulo": strategy.get("nombre") or asset,
            "subtitulo": f"{asset} · {points[0][0].isoformat()} al {points[-1][0].isoformat()}",
            "serie": {"nombre": asset, "moneda": currency, "puntos": [[d.isoformat(), round(c, 4)] for d, c in points]},
            "lineas": lines, "compra": round(entry, 4) if entry else None, "metricas": metrics}
