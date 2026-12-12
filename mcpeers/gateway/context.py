from __future__ import annotations

import datetime as dt
import os
from typing import Any

from mcpeers.gateway import audit, mandates, policy, requests, state
from mcpeers.gateway.upstream import Upstream


def market_open(t: dt.datetime) -> bool:
    return t.weekday() < 5 and 11 <= t.hour < 17


def usd_rate() -> float:
    return float(os.environ.get("DOLAR_REFERENCIA", "1450"))


def order_fields(args: dict[str, Any]) -> dict[str, Any]:
    return {"symbol": str(args.get("asset") or args.get("symbol") or "").upper(),
            "market": args.get("market") or "BCBA", "term": args.get("settlement_term") or "t1",
            "side": str(args.get("side") or "buy").lower(), "quantity": args.get("quantity"),
            "amount": args.get("amount"), "limit_price": args.get("limit_price") or args.get("price")}


async def unit_price(upstream: Upstream, f: dict[str, Any]) -> tuple[float, str]:
    quote = await upstream.call_json("get_asset_quote", {"symbol": f["symbol"], "market": f["market"], "term": f["term"]})
    trade = quote.get("trade") or {}
    per_lot = float(quote.get("units_per_lot") or trade.get("units_per_lot") or 1)
    currency = (trade.get("lot_price") or {}).get("currency", "ARS")
    book = quote.get("asks" if f["side"] == "buy" else "bids") or []
    lot = (float(f["limit_price"]) if f["limit_price"] else float(book[0]["price"]) if book
           else float((trade.get("lot_price") or {}).get("value") or 0))
    if lot <= 0:
        raise ValueError(f"IOL no devolvió un precio para {f['symbol']}")
    return lot / per_lot, currency


async def order_amount(upstream: Upstream, args: dict[str, Any]) -> tuple[float, str, dict[str, Any]]:
    f = order_fields(args)
    price, currency = await unit_price(upstream, f)
    if f["amount"]:
        total = float(f["amount"])
    elif f["quantity"]:
        total = float(f["quantity"]) * price
    else:
        raise ValueError("La orden no tiene ni cantidad ni monto")
    return total, currency, f


async def build(upstream: Upstream, tool: str, args: dict[str, Any], principal: str,
                extra: dict[str, Any] | None = None) -> dict[str, Any]:
    params = policy.params(upstream.kind)
    approval = requests.approved_for(tool, args, principal)
    if policy.action_of(tool) != "order":
        return {"aprobada": approval is not None}
    total, currency, f = await order_amount(upstream, args)
    amount = total * (usd_rate() if currency == "USD" else 1)
    now = state.now()
    today = [e for e in audit.orders_today(now.date()) if dt.datetime.fromisoformat(e["ts"]) <= now]
    scope = (extra or {}).get("mandato_id") or None
    last = max((dt.datetime.fromisoformat(e["ts"]) for e in today if (e.get("mandato") or None) == scope), default=None)
    return {
        **mandates.PERSON, **(extra or {}),
        **{k: params[k] for k in ("tope_orden", "tope_diario", "umbral_aprobacion", "cooldown", "respetar_horario")},
        "activos_permitidos": [f["symbol"]] if "*" in params["activos_permitidos"] else params["activos_permitidos"],
        "simbolo": f["symbol"],
        "monto_ars": round(amount),
        "monto_dia": round(sum(float(e.get("monto_ars") or 0) for e in today)),
        "en_horario": market_open(now),
        "segundos_desde_ultima": int((now - last).total_seconds()) if last else 10**9,
        "aprobada": approval is not None,
    }
