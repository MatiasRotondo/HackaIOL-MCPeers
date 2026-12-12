from __future__ import annotations

import datetime as dt
import math
from typing import Any

from mcpeers.gateway import mandates, notify, state
from mcpeers.inversiones import grafico

NAME = "SPY en baja (demo)"
REASONS = ["✅ SPY 112,40 vs. media de 10 semanas 109,19", "✅ Es lunes: la estrategia opera los lunes",
           "Datos ILUSTRATIVOS de la demo: no son del mercado"]
STRATEGY = {"nombre": NAME, "activo": "SPY", "mercado": "BCBA", "lado": "buy", "dia_semana": 0, "dias_semana": [],
            "condiciones": [{"tipo": "media_movil", "activo": "SPY", "operador": "mayor", "umbral_pct": None,
                             "semanas": 10, "par": None, "contra_activo": None, "contra_par": None}],
            "monto": {"tipo": "cantidad", "valor": 1}, "mandato": {"activos": ["SPY"], "tope_orden_ars": 150000,
                                                                  "tope_diario_ars": 300000, "solo_limite": True,
                                                                  "vence": "2099-12-31", "autonoma": False},
            "supuestos": []}


def readings(today: dt.date) -> dict[str, Any]:
    bars = [{"date": (today - dt.timedelta(days=i)).isoformat(),
             "close": round(100 + 8 * math.sin(i / 9) + (200 - i) * 0.05, 2)}
            for i in range(200, 0, -1) if (today - dt.timedelta(days=i)).weekday() < 5]
    data: dict[str, Any] = {}
    for call in grafico.needed(STRATEGY, today):
        if call["tool"] == "get_price_history":
            data[call["clave"]] = {"bars": bars}
        elif call["tool"] == "get_asset_quote":
            data[call["clave"]] = {"trade": {"lot_price": {"value": 112.4, "currency": "ARS"}}, "units_per_lot": 1}
        else:
            data[call["clave"]] = {"positions": [{"asset": {"symbol": "SPY"}, "average_entry_lot_price": 104.0}]}
    return data


def chart(today: dt.date | None = None) -> dict[str, Any]:
    today = today or state.now().date()
    built = grafico.build(STRATEGY, readings(today), today)
    if built is None:
        raise RuntimeError("no pude armar el gráfico de la demo")
    return built


async def notice(username: str | None) -> dict[str, Any]:
    spec = chart()
    mandates.add_notice("demo", REASONS, spec, owner=username, nombre=NAME)
    await notify.notice("demo", REASONS, spec, NAME)
    return spec
