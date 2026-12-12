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


PANEL = {"type": "object", "additionalProperties": False,
         "required": ["tipo", "titulo", "activos", "semanas", "metrica", "juntos"],
         "properties": {"tipo": {"type": "string", "enum": ["linea", "barras", "posiciones"]},
                        "titulo": {"type": "string"}, "activos": {"type": "array", "items": {"type": "string"}},
                        "semanas": {"type": "integer"},
                        "metrica": {"type": "string", "enum": ["precio", "rendimiento_pct"]},
                        "juntos": {"type": "boolean"}}}
SPEC = {"type": "object", "additionalProperties": False, "required": ["a_medida", "titulo", "paneles"],
        "properties": {"a_medida": {"type": "boolean"}, "titulo": {"type": "string"},
                       "paneles": {"type": "array", "items": PANEL}}}
SPEC_SYSTEM = """\
Convertís el pedido de un gráfico o un dashboard en una especificación. No calculás ni opinás: los números los calcula el código.
- a_medida: true si la persona pide un gráfico o dashboard con una forma concreta (tipo, período, comparación, métrica,
  varios paneles); false si solo pide ver cómo viene algo en general.
- paneles: uno por cada cosa que pide ver, en el orden en que las pide, máximo 6.
- tipo: "barras" para comparar un valor por activo, "linea" para la evolución en el tiempo, "posiciones" para la
  tabla de tenencias actuales de la persona (ahí activos va vacío).
- activos: símbolos como cotizan en IOL (BCBA), en mayúsculas, máximo 4 por panel. semanas: el período pedido
  (1 mes = 4, 3 meses = 13, 6 meses = 26).
- metrica: "rendimiento_pct" para variaciones o rendimientos, "precio" para precios.
- juntos: true si pide ver los activos en un mismo gráfico. Títulos cortos, en castellano, sin recomendar nada."""


async def ask_spec(pedido: str, llm: Any = None) -> dict[str, Any] | None:
    try:
        from mcpeers.agent import interpreter

        llm = llm or interpreter.client()
        response = await llm.beta.messages.create(
            model=interpreter.MODEL, max_tokens=2048, system=SPEC_SYSTEM,
            messages=[{"role": "user", "content": pedido}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SPEC}},
            betas=interpreter.BETAS, fallbacks="default")
        spec = json.loads("".join(b.text for b in response.content if b.type == "text"))
    except Exception:
        return None
    panels = []
    for panel in (spec.get("paneles") or [])[:6]:
        panel["activos"] = [str(a).upper() for a in panel.get("activos") or []
                            if re.fullmatch(r"[A-Za-z0-9]{1,8}", str(a))][:4]
        panel["semanas"] = min(max(int(panel.get("semanas") or 26), 1), 104)
        if panel.get("tipo") == "posiciones" or panel["activos"]:
            panels.append(panel)
    spec["paneles"] = panels
    return spec if spec.get("a_medida") and panels else None


async def _positions(s: Surface, panel: dict[str, Any], gateway: clients.Remote, user: str | None) -> tuple[str, str]:
    try:
        portfolio = await gateway.call("get_portfolio", {}, user=user)
    except Exception:
        portfolio = {}
    rows = []
    for p in (portfolio or {}).get("positions") or []:
        asset = p.get("asset") or {}
        gain = p.get("gain_pct")
        rows.append([asset.get("symbol") or "—", f"{float(p.get('quantity') or 0):g}", "$" + _fmt(float(p.get("lot_price") or 0)),
                     "$" + _fmt(float(p.get("valuation") or 0)), f"{float(gain):+.2f}%" if gain is not None else "—"])
    if not rows:
        return s.card(s.text(panel["titulo"], "h4"), s.text("No pude leer las posiciones.", "caption")), "sin posiciones"
    block = s.card(s.text(panel["titulo"], "h4"),
                   s.table(["Activo", "Cantidad", "Precio", "Valuación", "Resultado"], rows))
    return block, f"{len(rows)} posiciones"


async def _chart_panel(s: Surface, panel: dict[str, Any], day: dt.date, gateway: clients.Remote,
                       user: str | None, cache: dict[tuple[str, int], list[tuple[dt.date, float]]]) -> tuple[str, str]:
    weeks, pct = panel["semanas"], panel["metrica"] == "rendimiento_pct"
    data = {}
    for a in panel["activos"]:
        if (a, weeks) not in cache:
            cache[(a, weeks)] = await _history(gateway, a, day, user, weeks)
        if cache[(a, weeks)]:
            data[a] = cache[(a, weeks)]
    if not data:
        return s.card(s.text(panel["titulo"], "h4"), s.text("No hay historia de precios para esos activos.", "caption")), \
            "sin datos"
    change = {a: (b[-1][1] / b[0][1] - 1) * 100 if b[0][1] else 0.0 for a, b in data.items()}
    period = f"{weeks} semanas"

    def line(a: str) -> dict[str, Any]:
        bars = data[a]
        step = max(1, len(bars) // 60)
        base = bars[0][1] or 1
        return {"name": a, "points": [{"x": d.isoformat(), "y": round((v / base - 1) * 100 if pct else v, 2)}
                                      for d, v in bars[::step]]}

    unit = "%" if pct else ""
    if panel["tipo"] == "barras":
        values = change if pct else {a: b[-1][1] for a, b in data.items()}
        charts = [s.chart("", [{"name": "valor", "points": [{"x": a, "y": round(v, 2)} for a, v in values.items()]}],
                          "bar", unit)]
    elif panel["juntos"] or len(data) == 1:
        charts = [s.chart("", [line(a) for a in data], "line", unit)]
    else:
        charts = [s.chart(a, [line(a)], "line", unit) for a in data]
    metrics = s.row(*[s.metric(f"{a} · {period}", f"{change[a]:+.1f}%") for a in data])
    block = s.card(s.text(panel["titulo"], "h4"), metrics, *charts)
    return block, "; ".join(f"{a} {change[a]:+.1f}% en {period}" for a in data)


async def custom(spec: dict[str, Any], day: dt.date, gateway: clients.Remote, user: str | None) -> dict[str, Any]:
    s = Surface()
    blocks, summary, cache = [], [], {}
    for panel in spec["paneles"]:
        if panel["tipo"] == "posiciones":
            block, line = await _positions(s, panel, gateway, user)
        else:
            block, line = await _chart_panel(s, panel, day, gateway, user, cache)
        blocks.append(block)
        summary.append(f"{panel['titulo']}: {line}")
    root = s.column(s.text(spec["titulo"], "h2"), *blocks,
                    s.text("Precios de cierre en BCBA. Datos de IOL a través del IOL Gateway. "
                           "No es asesoramiento financiero (Ley 26.831 / CNV).", "caption"))
    return {"a2ui": s.messages(root), "resumen": spec["titulo"] + ". " + " | ".join(summary)}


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
