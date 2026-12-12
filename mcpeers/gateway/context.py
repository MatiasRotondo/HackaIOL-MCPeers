from __future__ import annotations

import datetime as dt
import os
from typing import Any

from mcpeers.gateway import audit, policy, requests, state
from mcpeers.gateway.upstream import Upstream


def market_open(t: dt.datetime) -> bool:
    return t.weekday() < 5 and 11 <= t.hour < 17


def usd_rate() -> float:
    return float(os.environ.get("DOLAR_REFERENCIA", "1450"))


async def build(upstream: Upstream, tool: str, args: dict[str, Any], principal: str) -> dict[str, Any]:
    params = policy.params()
    approval = requests.approved_for(tool, args, principal)
    if policy.action_of(tool) != "order":
        return {"aprobada": approval is not None}
    check = await upstream.call_json("validate_order", {k: args[k] for k in ("symbol", "side", "quantity", "price")
                                                         if args.get(k) is not None})
    amount = float(check["total"]) * (usd_rate() if check.get("moneda") == "USD" else 1)
    now = state.now()
    today = [e for e in audit.orders_today(now.date()) if dt.datetime.fromisoformat(e["ts"]) <= now]
    last = max((dt.datetime.fromisoformat(e["ts"]) for e in today), default=None)
    return {
        **{k: params[k] for k in ("activos_permitidos", "tope_orden", "tope_diario", "umbral_aprobacion", "cooldown",
                                  "respetar_horario")},
        "simbolo": str(args.get("symbol", "")).upper(),
        "monto_ars": round(amount),
        "monto_dia": round(sum(float(e.get("monto_ars", 0)) for e in today)),
        "en_horario": market_open(now),
        "segundos_desde_ultima": int((now - last).total_seconds()) if last else 10**9,
        "aprobada": approval is not None,
    }
