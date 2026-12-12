from __future__ import annotations

import datetime as dt
import json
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


SPEC = {"type": "object", "additionalProperties": False,
        "required": ["a_medida", "activos", "semanas", "tipo", "metrica", "juntos", "titulo"],
        "properties": {"a_medida": {"type": "boolean"},
                       "activos": {"type": "array", "items": {"type": "string"}},
                       "semanas": {"type": "integer"}, "tipo": {"type": "string", "enum": ["linea", "barras"]},
                       "metrica": {"type": "string", "enum": ["precio", "rendimiento_pct"]},
                       "juntos": {"type": "boolean"}, "titulo": {"type": "string"}}}
SPEC_SYSTEM = """\
Convertís el pedido de un gráfico en una especificación. No calculás ni opinás: los números los calcula el código.
- a_medida: true si la persona pide un gráfico con una forma concreta (tipo, período, comparación, métrica); false si
  solo pide ver cómo viene algo en general.
- activos: símbolos como cotizan en IOL (BCBA), en mayúsculas, máximo 4. semanas: el período pedido (3 meses = 13).
- tipo: "barras" para comparar un valor por activo, "linea" para ver la evolución en el tiempo.
- metrica: "rendimiento_pct" para variaciones o rendimientos, "precio" para precios.
- juntos: true si pide verlos en un mismo gráfico. titulo: corto, en castellano, sin recomendar nada."""


async def ask_spec(pedido: str, llm: Any = None) -> dict[str, Any] | None:
    try:
        from mcpeers.agent import interpreter

        llm = llm or interpreter.client()
        response = await llm.beta.messages.create(
            model=interpreter.MODEL, max_tokens=1024, system=SPEC_SYSTEM,
            messages=[{"role": "user", "content": pedido}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SPEC}},
            betas=interpreter.BETAS, fallbacks="default")
        spec = json.loads("".join(b.text for b in response.content if b.type == "text"))
    except Exception:
        return None
    spec["activos"] = [str(a).upper() for a in spec.get("activos") or [] if re.fullmatch(r"[A-Za-z0-9]{1,8}", str(a))][:4]
    spec["semanas"] = min(max(int(spec.get("semanas") or 26), 1), 104)
    return spec if spec.get("a_medida") and spec["activos"] else None


async def custom(spec: dict[str, Any], day: dt.date, gateway: clients.Remote, user: str | None) -> dict[str, Any]:
    s = Surface()
    weeks, pct = spec["semanas"], spec["metrica"] == "rendimiento_pct"
    data = {a: await _history(gateway, a, day, user, weeks) for a in spec["activos"]}
    data = {a: b for a, b in data.items() if b}
    if not data:
        root = s.card(s.text(spec["titulo"], "h3"), s.text("No hay historia de precios para esos activos.", "caption"))
        return {"a2ui": s.messages(root), "resumen": "Sin datos para graficar."}
    change = {a: (b[-1][1] / b[0][1] - 1) * 100 if b[0][1] else 0.0 for a, b in data.items()}
    period = f"{weeks} semanas"

    def line(a: str) -> dict[str, Any]:
        bars = data[a]
        step = max(1, len(bars) // 60)
        base = bars[0][1] or 1
        return {"name": a, "points": [{"x": d.isoformat(), "y": round((v / base - 1) * 100 if pct else v, 2)}
                                      for d, v in bars[::step]]}

    if spec["tipo"] == "barras":
        values = change if pct else {a: b[-1][1] for a, b in data.items()}
        charts = [s.chart(spec["titulo"], [{"name": "valor", "points": [{"x": a, "y": round(v, 2)} for a, v in values.items()]}],
                          "bar", "%" if pct else "")]
    elif spec["juntos"]:
        charts = [s.chart(spec["titulo"], [line(a) for a in data])]
    else:
        charts = [s.chart(f"{a}: {'rendimiento %' if pct else 'cierres'}", [line(a)]) for a in data]
    metrics = s.row(*[s.metric(f"{a} · {period}", f"{change[a]:+.1f}%") for a in data])
    root = s.column(s.text(spec["titulo"], "h2"), s.card(metrics, *charts),
                    s.text(f"Últimas {period}, precios de cierre en BCBA. Datos de IOL a través del IOL Gateway. "
                           "No es asesoramiento financiero (Ley 26.831 / CNV).", "caption"))
    return {"a2ui": s.messages(root),
            "resumen": spec["titulo"] + ": " + "; ".join(f"{a} {change[a]:+.1f}% en {period}" for a in data)}


async def _history(gateway: clients.Remote, symbol: str, today: dt.date,
                   user: str | None = None, weeks: int = 26) -> list[tuple[dt.date, float]]:
    try:
        payload = await gateway.call("get_price_history", {"symbol": symbol, "market": "BCBA",
                                                           "from_date": (today - dt.timedelta(weeks=weeks)).isoformat(),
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
    spec = await ask_spec(pedido)
    if spec:
        return await custom(spec, day, gateway, user)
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
