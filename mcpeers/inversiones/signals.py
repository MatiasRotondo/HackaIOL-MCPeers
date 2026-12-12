from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass, field
from typing import Any

from mcpeers.inversiones import strategy as st


@dataclass
class Result:
    fires: bool
    reasons: list[str] = field(default_factory=list)
    order: dict[str, Any] | None = None
    note: str = ""


def key(tool: str, args: dict[str, Any]) -> str:
    return f"{tool}:{json.dumps(args, sort_keys=True)}"


def normalize(data: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for raw_key, value in (data or {}).items():
        tool, _, raw_args = str(raw_key).partition(":")
        try:
            out[key(tool, json.loads(raw_args))] = value
        except ValueError:
            out[raw_key] = value
    return out


def _quote(symbol: str, market: str) -> tuple[str, dict[str, Any]]:
    return "get_asset_quote", {"symbol": symbol, "market": market, "term": "t1"}


def _history(symbol: str, market: str, today: dt.date, weeks: int) -> tuple[str, dict[str, Any]]:
    start = today - dt.timedelta(weeks=weeks + 2)
    return "get_price_history", {"symbol": symbol, "market": market, "from_date": start.isoformat(),
                                 "to_date": today.isoformat()}


def needed(strategy: dict[str, Any], today: dt.date) -> list[dict[str, Any]]:
    market = strategy["mercado"]
    calls = [_quote(strategy["activo"], market)]
    if strategy["monto"]["tipo"] == "pct_saldo":
        calls.append(("get_balance", {}))
    for c in strategy["condiciones"]:
        if c["tipo"] == "variacion_semanal":
            calls.append(_history(c["activo"], market, today, 3))
        elif c["tipo"] == "media_movil":
            calls += [_history(c["activo"], market, today, int(c["semanas"])), _quote(c["activo"], market)]
        elif c["tipo"] == "variacion_desde_compra":
            calls += [("get_portfolio", {}), _quote(c["activo"], market)]
        else:
            calls += [_quote(s, market) for s in (c["activo"], c["par"], c["contra_activo"], c["contra_par"])]
    unique = {key(t, a): {"tool": t, "args": a, "clave": key(t, a)} for t, a in calls}
    return list(unique.values())


def _bars(payload: Any) -> list[tuple[dt.date, float]]:
    rows = (payload or {}).get("bars") or (payload or {}).get("barras") or []
    out = []
    for b in rows:
        day = b.get("date") or b.get("fecha")
        close = b.get("close") if b.get("close") is not None else b.get("cierre")
        if day and close is not None:
            out.append((dt.date.fromisoformat(str(day)[:10]), float(close)))
    return sorted(out)


def weekly_closes(payload: Any, today: dt.date) -> list[float]:
    current = today.isocalendar()[:2]
    weeks: dict[tuple[int, int], tuple[dt.date, float]] = {}
    for day, close in _bars(payload):
        week = day.isocalendar()[:2]
        if week >= current:
            continue
        if week not in weeks or day > weeks[week][0]:
            weeks[week] = (day, close)
    return [weeks[w][1] for w in sorted(weeks)]


def last_price(quote: Any, side: str = "buy") -> tuple[float, str, float]:
    quote = quote or {}
    trade = quote.get("trade") or {}
    per_lot = float(quote.get("units_per_lot") or trade.get("units_per_lot") or 1)
    currency = (trade.get("lot_price") or {}).get("currency") or quote.get("moneda") or "ARS"
    book = quote.get("asks" if side == "buy" else "bids") or []
    lot = book[0]["price"] if book else (trade.get("lot_price") or {}).get("value") or quote.get("ultimoPrecio")
    if not lot:
        raise ValueError("la cotización no trae precio")
    return float(lot), currency, per_lot


def cash(balance: Any, currency: str) -> float:
    balance = balance or {}
    real = balance.get("arg_usd" if currency == "USD" else "arg_ars")
    if real:
        return float((real.get("available") or {}).get("t0") or 0)
    for account in balance.get("cuentas", []):
        if account.get("moneda") == currency:
            return float(account.get("disponible") or 0)
    return 0.0


def entry_price(portfolio: Any, symbol: str) -> float | None:
    portfolio = portfolio or {}
    for p in portfolio.get("positions") or []:
        if ((p.get("asset") or {}).get("symbol") or "").upper() == symbol.upper():
            return float(p.get("average_entry_lot_price") or 0) or None
    for p in portfolio.get("activos") or []:
        if str(p.get("simbolo", "")).upper() == symbol.upper():
            return float(p.get("ppc") or 0) or None
    return None


def _compare(value: float, operator: str, threshold: float) -> bool:
    return value > threshold if operator == "mayor" else value < threshold


def _pct(x: float) -> str:
    return f"{x:+.2f} %".replace(".", ",")


def condition(c: dict[str, Any], data: dict[str, Any], market: str, today: dt.date) -> tuple[bool | None, str]:
    if c["tipo"] == "variacion_semanal":
        closes = weekly_closes(data.get(key(*_history(c["activo"], market, today, 3))), today)
        if len(closes) < 2:
            return None, f"no hay dos semanas cerradas de {c['activo']}"
        change = (closes[-1] / closes[-2] - 1) * 100
        return _compare(change, c["operador"], float(c["umbral_pct"] or 0)), f"{c['activo']} la semana anterior: {_pct(change)}"
    if c["tipo"] == "media_movil":
        weeks = int(c["semanas"])
        closes = weekly_closes(data.get(key(*_history(c["activo"], market, today, weeks))), today)
        if len(closes) < weeks:
            return None, f"hay {len(closes)} semanas de historia de {c['activo']} y hacen falta {weeks}"
        average = sum(closes[-weeks:]) / weeks
        price, _, _ = last_price(data.get(key(*_quote(c["activo"], market))))
        return _compare(price, c["operador"], average), f"{c['activo']} {price:,.2f} vs. media de {weeks} semanas {average:,.2f}"
    if c["tipo"] == "variacion_desde_compra":
        entry = entry_price(data.get(key("get_portfolio", {})), c["activo"])
        if not entry:
            return None, f"no hay tenencia de {c['activo']} con precio de compra"
        price, _, _ = last_price(data.get(key(*_quote(c["activo"], market))), "sell")
        change = (price / entry - 1) * 100
        return _compare(change, c["operador"], float(c["umbral_pct"] or 0)), f"{c['activo']} desde la compra: {_pct(change)}"
    prices = {}
    for s in (c["activo"], c["par"], c["contra_activo"], c["contra_par"]):
        prices[s], _, _ = last_price(data.get(key(*_quote(s, market))))
    implied = prices[c["activo"]] / prices[c["par"]]
    other = prices[c["contra_activo"]] / prices[c["contra_par"]]
    gap = (implied / other - 1) * 100
    return (_compare(gap, c["operador"], float(c["umbral_pct"] or 0)),
            f"dólar implícito {c['activo']}/{c['par']} {implied:,.2f} vs. {c['contra_activo']}/{c['contra_par']} "
            f"{other:,.2f}: brecha {_pct(gap)}")


def order_for(strategy: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    market = strategy["mercado"]
    lot, currency, per_lot = last_price(data.get(key(*_quote(strategy["activo"], market))), strategy["lado"])
    unit = lot / per_lot
    amount = strategy["monto"]
    if amount["tipo"] == "cantidad":
        quantity = float(amount["valor"])
    else:
        budget = float(amount["valor"]) if amount["tipo"] == "ars" else \
            cash(data.get(key("get_balance", {})), currency) * float(amount["valor"]) / 100
        quantity = float(math.floor(budget / unit))
    if quantity <= 0:
        raise ValueError(f"el monto no alcanza para una unidad de {strategy['activo']} ({unit:,.2f} {currency})")
    return {"asset": strategy["activo"], "market": market, "side": strategy["lado"], "type": "limit",
            "settlement_term": "t1", "quantity": quantity, "limit_price": round(lot, 2)}


def evaluate(strategy: dict[str, Any], data: dict[str, Any], today: dt.date) -> Result:
    days = st.days_of(strategy)
    if days and today.weekday() not in days:
        return Result(False, note="hoy no es el día de la estrategia")
    reasons, missing = [], []
    for c in strategy["condiciones"]:
        try:
            ok, text = condition(c, data, strategy["mercado"], today)
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
            ok, text = None, f"no pude evaluar {c['tipo']} de {c['activo']}: {exc}"
        if ok is None:
            missing.append(text)
        else:
            reasons.append(("✅ " if ok else "❌ ") + text)
    if missing:
        return Result(False, reasons, note="faltan datos: " + "; ".join(missing))
    if any(r.startswith("❌") for r in reasons):
        return Result(False, reasons, note="no se cumplen todas las condiciones")
    try:
        return Result(True, reasons, order_for(strategy, data))
    except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
        return Result(False, reasons, note=f"se cumple, pero no pude armar la orden: {exc}")
