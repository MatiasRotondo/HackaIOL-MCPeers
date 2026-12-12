from __future__ import annotations

import re
from typing import Any

from mcp import types

from mcpeers.gateway import chartdata, ui
from mcpeers.a2ui import Surface

NOTE = "No es asesoramiento financiero (Ley 26.831 / CNV)."


def _plain(reason: str) -> str:
    return re.sub(r"\[[a-z_]+\]\s*", "", reason or "").strip()


def _ars(x: Any) -> str:
    try:
        return "$" + f"{float(x):,.0f}".replace(",", ".")
    except (TypeError, ValueError):
        return "—"


def _mandate_table(s: Surface, strategy: dict[str, Any]) -> str:
    m = strategy.get("mandato") or {}
    return s.table(["Mandato", ""], [
        ["Activos", ", ".join(m.get("activos") or [])],
        ["Tope por orden", _ars(m.get("tope_orden_ars"))],
        ["Tope por día", _ars(m.get("tope_diario_ars"))],
        ["Solo órdenes límite", "sí" if m.get("solo_limite") else "no"],
        ["Vence", m.get("vence") or "—"],
    ])


def _chart_blocks(s: Surface, spec: Any) -> list[str]:
    data = chartdata.clean(spec)
    if data is None:
        return []
    points = data["points"][::max(1, -(-len(data["points"]) // 60))]
    if points[-1] != data["points"][-1]:
        points.append(data["points"][-1])
    days = [d.isoformat() for d, _ in points]
    series = [{"name": data["asset"] or "Precio", "points": [{"x": x, "y": round(v, 2)} for x, (_, v) in zip(days, points)]}]
    references = data["lines"] + ([("Tu precio de compra", data["entry"])] if data["entry"] else [])
    for name, level in references[:3]:
        series.append({"name": name, "points": [{"x": x, "y": round(level, 2)} for x in days]})
    blocks = [s.row(*[s.metric(title, value) for title, value in data["metrics"]])] if data["metrics"] else []
    return blocks + [s.chart(data["subtitulo"] or data["titulo"], series)]


def _notice_block(s: Surface, notice: dict[str, Any]) -> str:
    name = notice.get("nombre") or notice.get("mandato_id") or "Estrategia"
    reasons = notice.get("razones") or []
    return s.card(s.row(s.text(f"🔔 {name}", "h3"), s.badge("Aviso", "alerta")),
                  s.text("\n".join(f"• {r}" for r in reasons)) if reasons else "",
                  *_chart_blocks(s, notice.get("grafico")))


def _signature_block(s: Surface, fid: str, f: dict[str, Any]) -> str:
    strategy = f["estrategia"]
    autonoma = bool((strategy.get("mandato") or {}).get("autonoma"))
    return s.card(
        s.row(s.text(strategy.get("nombre") or "Estrategia", "h3"),
              s.badge("Autónoma: opera sola dentro del mandato" if autonoma else "Manual: cada orden te pide OK",
                      "alerta" if autonoma else "ok")),
        s.text("Lo que pediste", "caption"),
        s.text(f"«{f['pedido']}»"),
        s.text("Lo que entendió el agente", "caption"),
        s.text("\n".join(f"• {d}" for d in f["descripcion"])),
        _mandate_table(s, strategy),
        s.text(f"Huella {f['huella'][:12]} · firma {fid}", "caption"),
        s.row(s.button("Firmar", "firmar", primary=True, firma_id=fid),
              s.button("Rechazar", "rechazar_firma", firma_id=fid)),
    )


def _order_block(s: Surface, pid: str, p: dict[str, Any]) -> str:
    a = p["args"]
    side = "Comprar" if a.get("side") == "buy" else "Vender"
    who = "Estrategia " + p["mandato"] if p.get("mandato") else "Vos, desde el chat"
    rows = order_rows(p) + [["Pide", who]]
    reasons = p.get("razones") or []
    return s.card(
        s.row(s.text(f"{side} {a.get('quantity') or ''} {a.get('asset') or a.get('symbol')}".strip(), "h3"),
              s.badge("Espera tu OK", "alerta")),
        s.table(["Detalle", ""], rows),
        s.text("Por qué pide tu OK: " + _plain(p["motivo"]), "caption"),
        s.text("\n".join(f"• {r}" for r in reasons)) if reasons else "",
        *_chart_blocks(s, p.get("grafico")),
        s.row(s.button("Aprobar", "aprobar", primary=True, pedido=pid),
              s.button("Rechazar", "rechazar_pedido", pedido=pid)),
    )


def signatures(items: dict[str, dict[str, Any]]) -> types.CallToolResult:
    s = Surface()
    blocks = [_signature_block(s, fid, f) for fid, f in items.items()]
    root = s.column(s.text("✍️ Revisá y firmá", "h2"), *blocks, s.text(NOTE, "caption"))
    names = ", ".join(f"{fid} ({f['estrategia'].get('nombre')})" for fid, f in items.items())
    return ui.card(f"✍️ Le mostré a la persona la estrategia para firmar: {names}. La firma o la rechaza ella en la "
                   "tarjeta (o por Telegram); vos no podés. No repitas el contenido.", s, root,
                   {fid: f["codigo"] for fid, f in items.items()})


def pending(sigs: dict[str, dict[str, Any]], orders: dict[str, dict[str, Any]],
            notices: list[dict[str, Any]]) -> types.CallToolResult:
    s = Surface()
    blocks = [_signature_block(s, fid, f) for fid, f in sigs.items()]
    blocks += [_order_block(s, pid, p) for pid, p in orders.items()]
    blocks = [_notice_block(s, n) for n in notices] + blocks
    if not blocks:
        blocks = [s.text("No hay nada esperando tu aprobación.")]
    only_notices = bool(notices) and not sigs and not orders
    title = ("Confirmá la orden" if len(orders) == 1 and not sigs and not notices
             else "Tus avisos" if only_notices else "Esperan tu OK")
    root = s.column(s.text(title, "h2"), *blocks)
    codes = {fid: f["codigo"] for fid, f in sigs.items()} | {pid: p["codigo"] for pid, p in orders.items()}
    summary = (f"Le mostré a la persona {len(sigs)} estrategias para firmar, {len(orders)} órdenes para aprobar y "
               f"{len(notices)} avisos. "
               "Decide ella en la tarjeta (o por Telegram); vos no podés aprobar nada.")
    return ui.card(summary, s, root, codes)


def strategies(mandates: dict[str, dict[str, Any]], sigs: dict[str, dict[str, Any]]) -> types.CallToolResult:
    s = Surface()
    blocks = []
    for mid, m in mandates.items():
        active = m["estado"] == "activo"
        tone = "ok" if active else "neutral"
        blocks.append(s.card(
            s.row(s.text(m["estrategia"].get("nombre") or mid, "h3"), s.badge(m["estado"], tone),
                  s.badge("autónoma" if m["autonoma"] else "manual", "alerta" if m["autonoma"] else "neutral")),
            s.text(f"«{m['pedido']}»", "caption"),
            _mandate_table(s, m["estrategia"]),
            s.row(s.button("Pausar", "pausar", mandato_id=mid) if active else "",
                  s.button("Borrar", "borrar", mandato_id=mid)),
        ))
    for fid, f in sigs.items():
        blocks.append(s.card(s.row(s.text(f["estrategia"].get("nombre") or fid, "h3"), s.badge("espera firma", "alerta")),
                             s.text(f"«{f['pedido']}»", "caption")))
    if not blocks:
        blocks = [s.text("Todavía no hay estrategias. Pedile una al agente.")]
    root = s.column(s.text("Tus estrategias", "h2"), *blocks)
    summary = "; ".join(f"{mid}: {m['estrategia'].get('nombre')} ({m['estado']}, "
                        f"{'autónoma' if m['autonoma'] else 'manual'})" for mid, m in mandates.items())
    return ui.card("Le mostré a la persona sus estrategias. " + (summary or "No hay mandatos."), s, root)


def receipt(title: str, lines: list[str], tone: str = "ok", error: bool = False,
            rows: list[list[Any]] | None = None) -> types.CallToolResult:
    s = Surface()
    root = s.card(s.status(title, _plain("\n".join(lines)), tone), s.table(["Detalle", ""], rows) if rows else "")
    return ui.card(title + ". " + " ".join(lines), s, root, error=error)


def order_rows(p: dict[str, Any]) -> list[list[Any]]:
    a = p["args"]
    price = f"$ {float(a['limit_price']):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") \
        if a.get("limit_price") else "a mercado"
    return [["Operación", ("Compra" if a.get("side") == "buy" else "Venta") + f" de {a.get('asset')}"],
            ["Cantidad", a.get("quantity") or "—"], ["Precio", price], ["Monto estimado", _ars(p.get("monto_ars"))],
            ["Mercado", f"{a.get('market')} · {str(a.get('settlement_term', '')).upper()}"]]


def view(messages: list[dict[str, Any]], summary: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=summary)],
                                structured_content={"a2ui": messages})
