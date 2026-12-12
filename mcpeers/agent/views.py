from __future__ import annotations

import datetime as dt
import re
from typing import Any

from mcpeers.a2ui import Surface
from mcpeers.agent import clients
from mcpeers.inversiones import signals

KNOWN = {"SPY", "GGAL", "YPF", "YPFD", "PAMP", "AL30", "AL30D", "GD30", "GD30D", "AAPL", "MELI", "IBIT", "QQQ",
         "KO", "TSLA", "NVDA", "MSFT", "GOOGL", "AMZN", "BMA", "TXAR", "ALUA", "CEPU", "TGSU2", "LOMA", "VIST"}


def _fmt(x: float) -> str:
    return f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def symbols(pedido: str, mandates: list[dict[str, Any]]) -> list[str]:
    words = re.findall(r"[A-Za-z][A-Za-z0-9]{1,5}", pedido or "")
    found = [w.upper() for w in words if w.upper() in KNOWN or (w.isupper() and len(w) >= 3)]
    if not found:
        found = [a for m in mandates for a in (m.get("estrategia") or {}).get("mandato", {}).get("activos", [])]
    return list(dict.fromkeys(found))[:3]


async def _history(gateway: clients.Remote, symbol: str, today: dt.date,
                   user: str | None = None) -> list[tuple[dt.date, float]]:
    try:
        payload = await gateway.call("get_price_history", {"symbol": symbol, "market": "BCBA",
                                                           "from_date": (today - dt.timedelta(weeks=26)).isoformat(),
                                                           "to_date": today.isoformat()}, user=user)
    except Exception:
        return []
    return signals._bars(payload)


def _mandates_block(s: Surface, mandates: list[dict[str, Any]]) -> str:
    rows = [[m["estrategia"].get("nombre") or m["mandato_id"], m.get("estado", "activo"),
             "autónoma" if m.get("autonoma") else "manual", ", ".join(m["estrategia"]["mandato"].get("activos") or []),
             m.get("vence") or "—"] for m in mandates]
    if not rows:
        return s.text("Todavía no firmaste estrategias.", "caption")
    return s.table(["Estrategia", "Estado", "Tipo", "Activos", "Vence"], rows)


async def build(pedido: str, today: str, gateway: clients.Remote, user: str | None = None) -> dict[str, Any]:
    day = dt.date.fromisoformat(today)
    listed = await gateway.call("mandatos_vigentes", {})
    mandates = listed.get("mandatos", []) if isinstance(listed, dict) else list(listed or [])
    if user:
        mandates = [m for m in mandates if m.get("usuario") == user]
    s = Surface()
    blocks, summary = [], []
    for symbol in symbols(pedido, mandates):
        bars = await _history(gateway, symbol, day, user)
        if not bars:
            blocks.append(s.card(s.text(symbol, "h3"), s.text("No hay historia de precios para mostrar.", "caption")))
            continue
        first, last = bars[0][1], bars[-1][1]
        change = (last / first - 1) * 100 if first else 0.0
        step = max(1, len(bars) // 60)
        points = [{"x": d.isoformat(), "y": round(v, 2)} for d, v in bars[::step]]
        blocks.append(s.card(
            s.row(s.text(symbol, "h3"), s.badge(f"{change:+.1f}% en 6 meses", "ok" if change >= 0 else "mal")),
            s.row(s.metric("Último cierre", "$" + _fmt(last)), s.metric("Hace 6 meses", "$" + _fmt(first)),
                  s.metric("Máximo", "$" + _fmt(max(v for _, v in bars)))),
            s.chart(f"{symbol}: cierres diarios", [{"name": symbol, "points": points}]),
        ))
        summary.append(f"{symbol} {change:+.1f}% en 6 meses (último ${_fmt(last)})")
    blocks.append(s.card(s.text("Tus estrategias", "h3"), _mandates_block(s, mandates)))
    root = s.column(s.text("Cómo viene", "h2"), *blocks,
                    s.text("Datos de IOL a través del IOL Gateway. No es asesoramiento financiero (Ley 26.831 / CNV).",
                           "caption"))
    summary.append(f"{len(mandates)} estrategias vigentes")
    return {"a2ui": s.messages(root), "resumen": "; ".join(summary)}
