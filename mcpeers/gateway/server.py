from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import anyio
from mcp import types
from mcp.server.lowlevel import Server

from mcpeers.gateway import agent_link, audit, cards, context, iol_link, mandates, notify, policy, requests, state, ui, web
from mcpeers.gateway.approval import Asker, Unavailable
from mcpeers.gateway.upstream import Pool, Upstream

HIDDEN = {"accept_ddjj", "update_access_mode"}
UNLISTED = {"place_order"}
IOL_UI = "ui://iol/"

INSTRUCTIONS = """\
Sos el asistente de inversiones de una persona con cuenta en InvertirOnline (IOL). Hablás en español rioplatense.
Todo pasa por el IOL Gateway, que aplica las reglas de la persona (policies en Cedar) antes de que algo llegue a IOL.
- Para anticipar si una orden pasa, usá simular_orden. Para ver las reglas, consultar_reglas.
- Para comprar o vender, usá preparar_orden: no ejecuta nada, le muestra a la persona una tarjeta con la orden y
  ella la confirma o la rechaza con su botón (o por Telegram). Vos no operás ni aprobás: solo la preparás.
  En rationale poné el motivo de la persona con sus palabras, o "unspecified".
- Si algo queda BLOQUEADO, explicá la regla en una línea que empiece con 🛑 y no intentes esquivarla.
- Cuando una orden se ejecuta, contalo en una línea que empiece con ✅.
- Nunca sugieras operar desde la web o la app de IOL: ahí la plata es real. Toda operación pasa por este Gateway.
- Si la cuenta de IOL no está conectada, pedile a la persona que reconecte el conector en Claude Desktop.
- Informás, simulás y explicás: nunca recomiendes comprar o vender. No es asesoramiento financiero (Ley 26.831 / CNV).
- Interfaz: lo único visual que ve la persona es lo que devuelven las tools del Gateway que traen su propia interfaz:
  crear_estrategia, estrategias, revisar_pendientes y mostrar (tarjetas del Gateway) y show_aum_evolution,
  show_portfolio_treemap o show_yield_curve (de IOL). Para "mostrame…" usá mostrar o la tool de IOL que corresponda.
- Gráficos y dashboards a medida: si la persona pide un gráfico, una comparación o un dashboard (aunque tenga varios
  paneles), llamá a mostrar UNA vez con el pedido completo. No busques los precios vos ni armes un artifact propio:
  la tarjeta del Gateway ya trae líneas, barras, varios paneles y las posiciones. No generes interfaces propias: nada de
  artifacts, widgets, visualizaciones, gráficos, diagramas, HTML, SVG ni tablas armadas por vos.
- Si una tool ya mostró su interfaz, no la repitas ni la rehagas: comentala en una o dos líneas de texto.
- Si para lo que pide la persona no hay una tool con interfaz, respondé en texto breve con los datos que devolvió el
  Gateway, sin armar una visualización.
"""

UI_TOOL_NOTE = (" Muestra su propia interfaz: mostrala tal cual y no generes gráficos, tablas, widgets ni artifacts "
                "propios con estos datos.")
UI_SHOWN = ("La interfaz ya se le mostró a la persona. No generes otra visualización, gráfico, tabla ni artifact con "
            "estos datos: comentala en una o dos líneas.")
ui_tools: set[str] = set()


def has_ui(tool: types.Tool) -> bool:
    meta = tool.meta or {}
    return bool((meta.get("ui") or {}).get("resourceUri") or meta.get("ui/resourceUri"))


def mark_ui(tool: types.Tool) -> types.Tool:
    if not has_ui(tool):
        return tool
    ui_tools.add(tool.name)
    return tool.model_copy(update={"description": (tool.description or "").rstrip() + UI_TOOL_NOTE})

_EMPTY = {"type": "object", "properties": {}}
_ORDER = {"type": "object", "properties": {
    "asset": {"type": "string"}, "market": {"type": "string", "enum": ["BCBA", "NYSE", "NASDAQ", "AMEX"]},
    "side": {"type": "string", "enum": ["buy", "sell"]}, "type": {"type": "string", "enum": ["limit", "market"]},
    "settlement_term": {"type": "string", "enum": ["t0", "t1"]}, "quantity": {"type": "number"},
    "amount": {"type": "number"}, "limit_price": {"type": "number"}}, "required": ["asset", "side"]}

OWN_TOOLS = [
    types.Tool(name="consultar_reglas", input_schema=_EMPTY,
               description="Las reglas de la persona (en castellano y en Cedar), sus parámetros y lo operado hoy."),
    types.Tool(name="preparar_orden", meta=ui.META,
               input_schema={**_ORDER, "properties": {**_ORDER["properties"], "rationale": {"type": "string"}}},
               description="Prepara una orden de compra o venta y se la muestra a la persona en una tarjeta para que "
                           "ELLA la confirme o la rechace con su botón (también le llega por Telegram). No ejecuta "
                           "nada por sí sola: si las reglas la bloquean, lo dice con el motivo." + UI_TOOL_NOTE),
    types.Tool(name="simular_orden", input_schema=_ORDER,
               description="Dice si una orden pasaría, pediría aprobación o quedaría bloqueada, y por qué. No ejecuta nada."),
    types.Tool(name="revisar_pendientes", input_schema=_EMPTY, meta=ui.META,
               description="Le muestra a la persona, en una tarjeta, las estrategias que esperan su firma y las órdenes "
                           "que esperan su aprobación. Ella decide con los botones de la tarjeta (o por Telegram); vos no "
                           "podés." + UI_TOOL_NOTE),
    types.Tool(name="crear_estrategia", input_schema={**_EMPTY, "properties": {"pedido": {"type": "string"}},
                                                      "required": ["pedido"]}, meta=ui.META,
               description="Le pide al agente de inversiones (por A2A) que convierta el pedido de la persona, con sus "
                           "palabras tal cual, en una estrategia con sus reglas, y le muestra a la persona una tarjeta con "
                           "lo que pidió vs. lo que entendió el agente para firmarla o rechazarla (también le llega por "
                           "Telegram). Si la firma como autónoma, el agente opera solo dentro de ese mandato." + UI_TOOL_NOTE),
    types.Tool(name="estrategias", input_schema=_EMPTY, meta=ui.META,
               description="Las estrategias de la persona en una tarjeta: los mandatos firmados (activos o pausados), con "
                           "un botón para pausar, y las que esperan firma." + UI_TOOL_NOTE),
    types.Tool(name="mostrar", input_schema={**_EMPTY, "properties": {"pedido": {"type": "string"}},
                                             "required": ["pedido"]}, meta=ui.META,
               description="Arma y muestra gráficos y dashboards A MEDIDA con los datos de IOL de la persona: uno o varios "
                           "paneles con gráficos de líneas o de barras, comparaciones de rendimiento o de precio entre "
                           "activos, cualquier período, y la tabla de sus posiciones. Usala SIEMPRE que la persona pida "
                           "un gráfico, una comparación, un dashboard o ver cómo viene algo: el agente de inversiones "
                           "(por A2A) interpreta el pedido, calcula las series y el Gateway muestra la tarjeta. Pasale "
                           "el pedido COMPLETO con sus palabras tal cual, con todos los paneles en una sola llamada. No "
                           "traigas vos los precios ni armes un artifact o dashboard propio." + UI_TOOL_NOTE),
    types.Tool(name="pausar_estrategia", input_schema={**_EMPTY, "properties": {"mandato_id": {"type": "string"}},
                                                       "required": ["mandato_id"]},
               description="Pausa una estrategia: el agente deja de operar con ese mandato."),
    types.Tool(name="borrar_estrategia", input_schema={**_EMPTY, "properties": {"mandato_id": {"type": "string"}},
                                                       "required": ["mandato_id"]},
               description="Borra una estrategia (activa o pausada): el mandato deja de existir, el agente ya no puede "
                           "operar con él y no aparece más en la lista. No se puede deshacer: para volver a tenerla hay "
                           "que crearla y firmarla de nuevo. El mandato_id sale de la tool estrategias."),
    types.Tool(name="pausar_todo", input_schema=_EMPTY, description="Botón de pánico: pausa todas las estrategias."),
    types.Tool(name="evaluar_estrategias", input_schema=_EMPTY,
               description="Le pide al agente (por A2A) que evalúe ya las estrategias firmadas."),
    types.Tool(name="verificar_audit", input_schema=_EMPTY,
               description="Verifica que el audit log esté íntegro (cadena de hashes) y muestra las últimas decisiones."),
]
OWN = {t.name for t in OWN_TOOLS}
CARD_TOOLS = {t.name for t in OWN_TOOLS if t.meta}
APP_TOOLS = [
    types.Tool(name="decidir_firma", meta=ui.APP_ONLY,
               description="Solo para la tarjeta: la persona firma o rechaza una estrategia con su código de un uso.",
               input_schema={**_EMPTY, "properties": {"firma_id": {"type": "string"}, "codigo": {"type": "string"},
                                                      "decision": {"type": "string", "enum": ["firmar", "rechazar"]}},
                             "required": ["firma_id", "codigo", "decision"]}),
    types.Tool(name="decidir_pedido", meta=ui.APP_ONLY,
               description="Solo para la tarjeta: la persona aprueba o rechaza una orden con su código de un uso.",
               input_schema={**_EMPTY, "properties": {"pedido": {"type": "string"}, "codigo": {"type": "string"},
                                                      "decision": {"type": "string", "enum": ["aprobar", "rechazar"]}},
                             "required": ["pedido", "codigo", "decision"]}),
]
APP_NAMES = {t.name for t in APP_TOOLS}

AGENT = "agente-inversiones"
_OBJ = {"type": "object"}
AGENT_TOOLS = [
    types.Tool(name="pedir_firma", description="Solo para el agente: le pide a la persona que firme una estrategia.",
               input_schema={**_OBJ, "properties": {"pedido": {"type": "string"}, "estrategia": {"type": "object"},
                                                     "usuario": {"type": "string"}},
                             "required": ["pedido", "estrategia"]}),
    types.Tool(name="mandatos_vigentes", description="Solo para el agente: los mandatos firmados y vigentes.",
               input_schema={**_OBJ, "properties": {}}),
    types.Tool(name="orden_de_estrategia",
               description="Solo para el agente: pide una orden en nombre de un mandato firmado. Si la estrategia es "
                           "autónoma y la orden entra en el mandato, se ejecuta; si no, queda pendiente o se bloquea.",
               input_schema={**_OBJ, "properties": {"mandato_id": {"type": "string"}, "orden": {"type": "object"},
                                                     "razones": {"type": "array", "items": {"type": "string"}},
                                                     "grafico": {"type": "object"}},
                             "required": ["mandato_id", "orden"]}),
    types.Tool(name="avisar", description="Solo para el agente: le deja un aviso a la persona sobre un mandato.",
               input_schema={**_OBJ, "properties": {"mandato_id": {"type": "string"},
                                                     "razones": {"type": "array", "items": {"type": "string"}},
                                                     "grafico": {"type": "object"}},
                             "required": ["mandato_id", "razones"]}),
]
AGENT_NAMES = {t.name for t in AGENT_TOOLS}


def text(message: str, data: dict[str, Any] | None = None, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=message)], structured_content=data,
                                is_error=error)


def as_json(data: dict[str, Any]) -> types.CallToolResult:
    return text(json.dumps(data, ensure_ascii=False, indent=2, default=str), data)


def token_of(ctx: Any) -> Any:
    from mcp.server.auth.middleware.auth_context import get_access_token

    scope = getattr(getattr(ctx, "request", None), "scope", None) or {}
    return getattr(scope.get("user"), "access_token", None) or get_access_token()


def agent_token() -> str | None:
    return os.environ.get("GATEWAY_AGENT_TOKEN") or None


def is_agent(ctx: Any) -> bool:
    expected = agent_token()
    headers = getattr(getattr(ctx, "request", None), "headers", None)
    if not expected or headers is None or headers.get("x-forwarded-for"):
        return False
    auth = headers.get("authorization", "")
    return auth.startswith("Bearer ") and secrets.compare_digest(auth[7:], expected)


def principal(ctx: Any, params: Any, secured: bool = False) -> str:
    if is_agent(ctx):
        return AGENT
    token = token_of(ctx)
    if token is not None and token.client_id == AGENT:
        return "sin-token"
    if token is not None:
        client = state.read("oauth_clients.json", {}).get(token.client_id) or {}
        return f"{(client.get('client_name') or 'cliente').lower()}·{token.client_id[:6]}"
    if secured:
        return "sin-token"
    client = getattr(getattr(ctx.session, "client_params", None), "client_info", None)
    if client is not None:
        return client.name
    meta = getattr(params, "meta", None) or {}
    meta = meta.model_dump(by_alias=True) if hasattr(meta, "model_dump") else meta
    return (meta.get("io.modelcontextprotocol/clientInfo") or {}).get("name", "cliente")


MAX_CHART_BYTES = 60_000


def bounded(chart: Any) -> dict[str, Any] | None:
    if not isinstance(chart, dict):
        return None
    return chart if len(json.dumps(chart, default=str)) <= MAX_CHART_BYTES else None


def username_of(ctx: Any) -> str | None:
    if is_agent(ctx):
        headers = getattr(getattr(ctx, "request", None), "headers", None)
        return state.clean_username(headers.get("x-usuario", "")) if headers is not None else None
    token = token_of(ctx)
    return state.clean_username(getattr(token, "subject", None) or "") if token is not None else None


def ars(x: Any) -> str:
    return "$" + f"{float(x):,.0f}".replace(",", ".")


def describe(p: dict[str, Any]) -> str:
    a = p["args"]
    side = "comprar" if a.get("side") == "buy" else "vender"
    amount = f" por {ars(p['monto_ars'])}" if p.get("monto_ars") else ""
    what = f"{a.get('quantity')} {a.get('asset') or a.get('symbol')}" if a.get("quantity") else \
        f"{a.get('asset') or a.get('symbol')}"
    return (f"⏳ {p['principal']} quiere {side} {what}{amount}.\n"
            f"Por qué pide tu OK: {p['motivo']}")


def raw_of(result: types.CallToolResult) -> dict[str, Any]:
    if result.structured_content:
        return dict(result.structured_content)
    try:
        return json.loads(" ".join(c.text for c in result.content if c.type == "text"))
    except ValueError:
        return {}


def iol_messages(raw: dict[str, Any]) -> str:
    body = raw.get("result") or raw
    msgs = [m.get("message") for m in body.get("messages") or [] if isinstance(m, dict) and m.get("message")]
    return " ".join(msgs) or str(body.get("message") or body.get("status") or "IOL no la aceptó")


def screen_validation(result: types.CallToolResult) -> types.CallToolResult | None:
    raw = result.structured_content or {}
    if not raw:
        try:
            raw = json.loads(" ".join(c.text for c in result.content if c.type == "text"))
        except ValueError:
            raw = {}
    body = json.dumps(raw)
    if "confirmation_url" in body:
        return text("🛑 Tu conexión con IOL está en modo Confirmar operaciones y pide confirmar en un link de IOL. "
                    "El Gateway no comparte esos links: en la web de IOL la plata es real. Reconectá el conector "
                    "eligiendo el modo Automático; las aprobaciones las da el Gateway.", {"decision": "deny"}, True)
    if '"requires_ddjj": true' in body:
        return text("🛑 Esta operación necesita una declaración jurada (DDJJ) de IOL. El Gateway no la acepta por "
                    "vos y no se puede completar desde acá.", {"decision": "deny"}, True)
    return None


class Gateway:
    def __init__(self, upstream: Upstream | None = None) -> None:
        self.pool = Pool(upstream)

    @property
    def upstream(self) -> Upstream:
        return self.pool.current()

    async def decide(self, tool: str, args: dict[str, Any], who: str, mandate: dict[str, Any] | None = None
                     ) -> tuple[policy.Decision, dict[str, Any]]:
        try:
            extra = mandates.context(mandate, args, state.now().date()) if mandate is not None or who == AGENT else None
            ctx = await context.build(self.upstream, tool, args, who, extra)
        except Exception as exc:
            return policy.Decision("deny", detail=f"No pude calcular el contexto de la regla: {exc}"), {}
        decision = policy.evaluate(who, tool, ctx)
        if self.pool.kind == "real" and policy.action_of(tool) in ("order", "operate"):
            if os.environ.get("IOL_LIVE") != "1":
                decision = policy.Decision("deny", detail="[cuenta_real] Operar contra IOL está desactivado en este "
                                                          "Gateway: hace falta IOL_LIVE=1.")
            elif decision.action == "allow" and not ctx.get("aprobada") and not ctx.get("mandato_autonomo"):
                decision = policy.Decision("ask", detail="[cuenta_real] Con una cuenta de IOL, toda operación "
                                                         "necesita tu aprobación.")
        audit.record("decision", principal=who, tool=tool, args=args, decision=decision.action,
                     reglas=[r.id for r in decision.rules], motivo=decision.reason, monto_ars=ctx.get("monto_ars"),
                     mandato=(mandate or {}).get("mandato_id"))
        return decision, ctx

    def guard(self, tool: str, decision: policy.Decision, ctx: dict[str, Any]) -> policy.Decision:
        if self.upstream.kind != "real" or policy.action_of(tool) not in ("order", "operate"):
            return decision
        if os.environ.get("IOL_LIVE") != "1":
            return policy.Decision("deny", detail="[cuenta_real] Operar contra IOL está desactivado en este Gateway: "
                                                  "hace falta IOL_LIVE=1.")
        if decision.action == "allow" and not ctx.get("aprobada") and not ctx.get("mandato_autonomo"):
            return policy.Decision("ask", detail="[cuenta_real] Con una cuenta de IOL, toda operación necesita tu "
                                                 "aprobación.")
        return decision

    async def prepare(self, args: dict[str, Any], who: str) -> types.CallToolResult:
        order = {"market": "BCBA", "settlement_term": "t1", "rationale": "unspecified",
                 **{k: v for k, v in args.items() if v is not None}}
        if not order.get("type"):
            order["type"] = "market" if order.get("amount") and not order.get("quantity") else "limit"
        if order["type"] == "limit" and not order.get("limit_price"):
            try:
                order["limit_price"] = await self.best_price(order)
            except Exception as exc:
                return cards.receipt("No pude preparar la orden", [f"No conseguí el precio en IOL: {exc}"], "mal")
        decision, ctx = await self.decide("place_order", order, who)
        if decision.action == "deny":
            return cards.receipt("Orden bloqueada por tus reglas", [decision.reason], "mal")
        if self.pool.is_live:
            try:
                check = await self.upstream.call("validate_order", order)
            except Exception as exc:
                return cards.receipt("No pude validar la orden con IOL", [str(exc)[:200]], "mal")
            raw = raw_of(check)
            if check.is_error or not (raw.get("result") or raw).get("validation_id"):
                return cards.receipt("IOL no aceptaría esta orden", [iol_messages(raw)], "mal")
        reason = decision.reason if decision.action == "ask" else "Confirmá la orden: el asistente no opera por vos."
        pid = requests.create("place_order", order, who, reason, monto_ars=ctx.get("monto_ars"))
        await notify.order(pid)
        return cards.pending({}, {pid: requests.get(pid)}, [])

    async def best_price(self, order: dict[str, Any]) -> float:
        quote = await self.upstream.call_json("get_asset_quote", {"symbol": order["asset"], "market": order["market"],
                                                                  "term": order["settlement_term"]})
        book = quote.get("asks" if order.get("side") == "buy" else "bids") or []
        price = float(book[0]["price"]) if book else float(((quote.get("trade") or {}).get("lot_price") or {}).get("value") or 0)
        if price <= 0:
            raise ValueError("sin precio")
        return price

    async def execute(self, tool: str, args: dict[str, Any], who: str, ctx: dict[str, Any],
                      mandate_id: str | None = None) -> types.CallToolResult:
        approval = requests.approved_for(tool, args, who)
        if approval:
            requests.consume(approval)
        elif ctx.get("aprobada"):
            return text("🛑 Esa aprobación ya se usó: no se ejecutó de nuevo.", error=True)
        if tool == "place_order" and not args.get("validation_id"):
            body = {k: v for k, v in args.items() if v is not None}
            check = await self.upstream.call("validate_order", body)
            blocked = check if check.is_error else screen_validation(check)
            if blocked:
                return blocked
            raw = raw_of(check)
            vid = (raw.get("result") or raw).get("validation_id")
            if not vid:
                return text(f"🛑 IOL no validó la orden: {iol_messages(raw)}", {"iol": raw}, True)
            args = {**body, "validation_id": vid}
        result = await self.upstream.call(tool, args)
        if tool.startswith("validate_") and not result.is_error:
            blocked = screen_validation(result)
            if blocked:
                return blocked
        if policy.action_of(tool) in ("order", "operate"):
            audit.record("ejecutada" if not result.is_error else "fallida", principal=who, tool=tool, args=args,
                         monto_ars=ctx.get("monto_ars"), aprobacion=approval, mandato=mandate_id)
        return result

    async def call(self, tool: str, args: dict[str, Any], who: str, asker: Asker) -> Any:
        decision, ctx = await self.decide(tool, args, who)
        if decision.action == "deny":
            return text(f"🛑 BLOQUEADO POR LAS REGLAS: {decision.reason}", {"decision": "deny"}, True)
        if decision.action == "allow":
            return await self.execute(tool, args, who, ctx)
        pid = requests.create(tool, args, who, decision.reason, monto_ars=ctx.get("monto_ars"))
        try:
            answer = await asker.ask("aprobar-" + pid, describe({**requests.get(pid), "id": pid}))
        except Unavailable:
            return text(f"⏳ Pedido {pid}: necesita la aprobación de la persona ({decision.reason}). Puede aprobarlo "
                        "con revisar_pendientes.", {"decision": "ask", "pedido": pid}, True)
        if answer is None:
            return asker.need(pid)
        return await self.settle(pid, answer, tool, args, who)

    async def settle(self, pid: str, answer: str, tool: str, args: dict[str, Any], who: str,
                     channel: str = "elicitation") -> types.CallToolResult:
        if answer == "pendiente":
            return text(f"⏳ Pedido {pid}: la persona no respondió; sigue pendiente.", {"pedido": pid}, True)
        record = requests.resolve(pid, answer, None, channel)
        if answer != "aprobar":
            return text(f"🛑 Pedido {pid}: la persona lo rechazó. No se ejecutó nada.", {"pedido": pid}, True)
        with state.as_user(state.CURRENT_USER.get() or record.get("usuario")):
            return await self.run_approved(pid, tool, args, who, record)

    async def run_approved(self, pid: str, tool: str, args: dict[str, Any], who: str,
                           record: dict[str, Any]) -> types.CallToolResult:
        mandate = mandates.get(record["mandato"]) if record.get("mandato") else None
        decision, ctx = await self.decide(tool, args, who, mandate)
        if decision.action != "allow":
            requests.consume(pid)
            return text(f"🛑 Aprobado, pero las reglas lo bloquean igual: {decision.reason}", {"pedido": pid}, True)
        result = await self.execute(tool, args, who, ctx, record.get("mandato"))
        result.content.insert(0, types.TextContent(type="text", text=f"✅ Pedido {pid} aprobado por la persona. "))
        return result

    async def create(self, pedido: str) -> Any:
        before = set(mandates.pending_signatures())
        try:
            task = await agent_link.send("interpretar_estrategia", {"pedido": pedido, "hoy": state.now().date().isoformat(),
                                                                    "anterior": None, "correccion": None,
                                                                    "usuario": state.CURRENT_USER.get()})
        except agent_link.AgentUnavailable as exc:
            return text(f"🔌 {exc}", error=True)
        if agent_link.needs_input(task):
            return text("❓ " + agent_link.status_text(task) + "\nPreguntale esto a la persona y volvé a llamar a "
                        "crear_estrategia con el pedido completo, sumando lo que conteste.")
        if not agent_link.completed(task):
            return text(f"El agente no pudo armar la estrategia: {agent_link.status_text(task)}", error=True)
        pending = mandates.pending_signatures()
        new = {f: pending[f] for f in pending if f not in before}
        if not new:
            return text("El agente interpretó el pedido pero no pidió la firma de ninguna estrategia.", error=True)
        return cards.signatures(new)

    def decide_signature(self, args: dict[str, Any]) -> types.CallToolResult:
        fid, decision = str(args.get("firma_id", "")), str(args.get("decision", ""))
        try:
            mandate = mandates.resolve_signature(fid, decision, str(args.get("codigo", "")), "tarjeta")
        except KeyError as exc:
            return cards.receipt("No se pudo registrar", [str(exc).strip("'\"")], "mal", True)
        if not mandate:
            return cards.receipt("Estrategia rechazada", [f"No firmaste {fid}: el agente no va a operar con ella."], "mal")
        how = ("Es autónoma: el agente opera solo dentro de este mandato." if mandate["autonoma"]
               else "Es manual: cada orden te va a pedir OK por Telegram.")
        return cards.receipt("Estrategia firmada", [f"Mandato {mandate['mandato_id']} activo hasta {mandate['vence']}.", how])

    async def decide_order(self, args: dict[str, Any]) -> types.CallToolResult:
        pid, answer = str(args.get("pedido", "")), str(args.get("decision", ""))
        p = requests.get(pid)
        if p and p["estado"] == requests.EXPIRED:
            return cards.receipt("El pedido venció", [f"Pasaron más de {requests.minutes()} minutos sin respuesta. "
                                                      "Si todavía lo querés, pedilo de nuevo."], "mal", True)
        if not p or p["estado"] != "pendiente":
            return cards.receipt("No se pudo registrar", [f"No hay un pedido pendiente con id {pid}."], "mal", True)
        if not secrets.compare_digest(str(args.get("codigo", "")).encode(), p["codigo"].encode()):
            return cards.receipt("No se pudo registrar", ["El código de aprobación no es válido."], "mal", True)
        result = await self.settle(pid, "aprobar" if answer == "aprobar" else "rechazar", p["tool"], p["args"],
                                   p["principal"], "tarjeta")
        rows = cards.order_rows(p)
        if answer != "aprobar":
            return cards.receipt("Orden rechazada", ["No se envió nada a IOL."], "mal", rows=rows)
        if result.is_error:
            body = " ".join(c.text for c in result.content if c.type == "text" and "aprobado por la persona" not in c.text)
            return cards.receipt("Orden no ejecutada", [body.strip()[:300]], "mal", rows=rows)
        info = raw_of(result)
        info = info.get("result") or info
        detail = f"IOL la recibió: orden #{info.get('order_id')}, estado {info.get('status')}." if info.get("order_id") \
            else "IOL la recibió."
        return cards.receipt("Orden enviada a IOL", [detail], "ok", rows=rows)

    async def show_view(self, pedido: str) -> Any:
        try:
            task = await agent_link.send("generar_vista", {"pedido": pedido, "hoy": state.now().date().isoformat(),
                                                           "usuario": state.CURRENT_USER.get()})
        except agent_link.AgentUnavailable as exc:
            return text(f"🔌 {exc}", error=True)
        if not agent_link.completed(task):
            return text(f"El agente no pudo armar la vista: {agent_link.status_text(task)}", error=True)
        view = agent_link.artifact(task, "vista") or {}
        messages = view.get("a2ui") if isinstance(view, dict) else None
        errors = ui.validate_view(messages)
        if errors:
            return text("🛑 El Gateway no muestra la vista del agente: " + "; ".join(errors), error=True)
        return cards.view(messages, "Le mostré a la persona la vista que armó el agente. " + str(view.get("resumen") or ""))

    async def agent(self, name: str, args: dict[str, Any]) -> types.CallToolResult:
        if name == "pedir_firma":
            owner = state.clean_username(str(args.get("usuario") or ""))
            if owner is None and self.pool.is_live:
                return text("Falta el usuario de la persona que pidió la estrategia.", error=True)
            try:
                fid = mandates.request_signature(str(args.get("pedido", "")), args.get("estrategia"), AGENT, owner)
            except ValueError as exc:
                return text(str(exc), error=True)
            await notify.signature(fid)
            return as_json({"firma_id": fid})
        if name == "mandatos_vigentes":
            items = mandates.active(state.now().date())
            return as_json({"mandatos": [{k: m.get(k) for k in ("mandato_id", "usuario", "estrategia", "huella",
                                                                "autonoma", "vence", "firmado")} for m in items]})
        if name == "avisar":
            chart = bounded(args.get("grafico"))
            mandates.add_notice(str(args.get("mandato_id", "")), [str(r) for r in args.get("razones", [])], chart)
            await notify.notice(str(args.get("mandato_id", "")), [str(r) for r in args.get("razones", [])], chart)
            return as_json({"ok": True})
        return await self.strategy_order(str(args.get("mandato_id", "")), dict(args.get("orden") or {}),
                                         [str(r) for r in args.get("razones", [])], args.get("grafico"))

    async def strategy_order(self, mid: str, order: dict[str, Any], reasons: list[str],
                             chart: Any = None) -> types.CallToolResult:
        mandate = mandates.get(mid)
        if not mandate or mandate["estado"] != "activo":
            return as_json({"resultado": "bloqueada", "detalle": f"No hay un mandato activo {mid}.", "pedido": None})
        with state.as_user(mandate.get("usuario")):
            return await self.strategy_order_for(mid, mandate, order, reasons, chart)

    async def strategy_order_for(self, mid: str, mandate: dict[str, Any], order: dict[str, Any],
                                 reasons: list[str], chart: Any = None) -> types.CallToolResult:
        order = {k: v for k, v in order.items() if v is not None}
        decision, ctx = await self.decide("place_order", order, AGENT, mandate)
        if decision.action == "deny":
            return as_json({"resultado": "bloqueada", "detalle": decision.reason, "pedido": None})
        if decision.action == "allow":
            result = await self.execute("place_order", order, AGENT, ctx, mid)
            body = " ".join(c.text for c in result.content if c.type == "text")[:500]
            return as_json({"resultado": "fallida" if result.is_error else "ejecutada", "detalle": body, "pedido": None})
        pid = requests.create("place_order", order, AGENT, decision.reason, monto_ars=ctx.get("monto_ars"),
                              mandato=mid, razones=reasons, grafico=bounded(chart))
        await notify.order(pid)
        return as_json({"resultado": "pendiente", "detalle": decision.reason, "pedido": pid})

    async def own(self, name: str, args: dict[str, Any], who: str, asker: Asker) -> Any:
        if name == "consultar_reglas":
            today = audit.orders_today(state.now().date())
            real = [{"id": "cuenta_real", "nivel": "ask", "motivo": "Con una cuenta de IOL, toda operación necesita tu "
                     "aprobación, salvo las de una estrategia autónoma dentro de su mandato."}] if self.pool.kind == "real" else []
            summary = policy.summary(self.pool.kind)
            return as_json({**summary, "reglas": summary["reglas"] + real, "operado_hoy_ars": sum(float(e.get("monto_ars") or 0) for e in today),
                            "pendientes": len(requests.pending()), "reloj": state.now().isoformat(timespec="minutes")})
        if name == "preparar_orden":
            return await self.prepare(args, who)
        if name == "simular_orden":
            try:
                ctx = await context.build(self.upstream, "place_order", args, who)
            except Exception as exc:
                return text(f"No pude simular la orden: {exc}", error=True)
            d = self.guard("place_order", policy.evaluate(who, "place_order", ctx), ctx)
            return as_json({"decision": d.action, "motivo": d.reason, "monto_ars": ctx.get("monto_ars")})
        if name == "revisar_pendientes":
            notices = [{**n, "nombre": n.get("nombre")
                        or ((mandates.get(n["mandato_id"]) or {}).get("estrategia") or {}).get("nombre")}
                       for n in mandates.take_notices()]
            return cards.pending(mandates.pending_signatures(), requests.pending(), notices)
        if name == "crear_estrategia":
            return await self.create(str(args.get("pedido", "")).strip())
        if name == "estrategias":
            return cards.strategies(mandates.all_(), mandates.pending_signatures())
        if name == "mostrar":
            return await self.show_view(str(args.get("pedido", "")).strip())
        if name == "pausar_estrategia":
            done = mandates.pause([str(args.get("mandato_id", ""))])
            return text(f"⏸️ Pausada: {done[0]}." if done else "No había un mandato activo con ese id.", error=not done)
        if name == "borrar_estrategia":
            done = mandates.delete([str(args.get("mandato_id", ""))])
            return text(f"🗑️ Borrada: {done[0]}. El agente ya no puede operar con ese mandato."
                        if done else "No había una estrategia con ese id.", error=not done)
        if name == "pausar_todo":
            done = mandates.pause([m["mandato_id"] for m in mandates.all_().values()])
            return text(f"⏸️ Pausé {len(done)} estrategias: {', '.join(done) or 'ninguna estaba activa'}.")
        if name == "evaluar_estrategias":
            try:
                task = await agent_link.send("evaluar_ahora", {"hoy": state.now().date().isoformat(),
                                                               "usuario": state.CURRENT_USER.get()})
            except agent_link.AgentUnavailable as exc:
                return text(f"🔌 {exc}", error=True)
            lines = (agent_link.artifact(task, "evaluacion") or {}).get("lineas") or [agent_link.status_text(task)]
            return text("El agente evaluó las estrategias:\n" + "\n".join(f"• {x}" for x in lines))
        return as_json({**audit.verify(), "ultimas": [e for e in audit.entries() if state.visible(e)][-8:]})


def build(upstream: Upstream | None = None) -> Server[Any]:
    gw = Gateway(upstream)

    async def settle_from_channel(pid: str, answer: str, channel: str) -> str:
        p = requests.get(pid) or {}
        result = await gw.settle(pid, answer, p["tool"], p["args"], p["principal"], channel)
        return " ".join(c.text for c in result.content if c.type == "text")

    @asynccontextmanager
    async def lifespan(_server: Any) -> AsyncGenerator[dict[str, Any]]:
        async with anyio.create_task_group() as tg:
            await gw.pool.start(tg)
            tg.start_soon(notify.poll, settle_from_channel)
            try:
                yield {"gateway": gw}
            finally:
                tg.cancel_scope.cancel()
                await gw.pool.stop()

    async def on_list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        with state.as_user(username_of(ctx)):
            return await list_tools(ctx, params)

    async def list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        try:
            tools = [mark_ui(t) for t in await gw.upstream.tools() if t.name not in HIDDEN | UNLISTED]
        except Exception:
            tools = []
        extra = AGENT_TOOLS if principal(ctx, params, gw.pool.is_live) == AGENT else []
        return types.ListToolsResult(tools=tools + OWN_TOOLS + APP_TOOLS + extra)

    async def on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> Any:
        user = username_of(ctx)
        who = principal(ctx, params, gw.pool.is_live)
        if gw.pool.is_live and who != AGENT and user is None:
            return text("🛑 No sé qué usuario sos: reconectá el conector del Gateway e ingresá tu usuario.", error=True)
        with state.as_user(user):
            return await call_tool(ctx, params, who)

    async def call_tool(ctx: Any, params: types.CallToolRequestParams, who: str) -> Any:
        name, args = params.name, dict(params.arguments or {})
        asker = Asker(ctx, params)
        if name in AGENT_NAMES:
            if who != AGENT:
                return text(f"🛑 {name} es solo para el agente de inversiones.", error=True)
            return await gw.agent(name, args)
        if name in APP_NAMES:
            if who == AGENT:
                return text(f"🛑 {name} es solo para la tarjeta de la persona.", error=True)
            if name == "decidir_firma":
                return gw.decide_signature(args)
            return await gw.decide_order(args)
        if name in OWN:
            return await gw.own(name, args, who, asker)
        if name in HIDDEN:
            reason = ("tiene efecto legal" if name == "accept_ddjj" else "cambia el modo de acceso a tu cuenta de IOL")
            return text(f"🛑 {name} {reason}: ningún agente la llama nunca.", error=True)
        if name in UNLISTED and who != AGENT:
            return await gw.prepare(args, who)
        try:
            result = await gw.call(name, args, who, asker)
        except iol_link.NotLinked as exc:
            return text(f"🔌 {exc} Reconectá el conector del Gateway en Claude Desktop para volver a loguearte en IOL.",
                        error=True)
        except Exception as exc:
            detail = "; ".join(str(e) for e in getattr(exc, "exceptions", [exc]))[:300]
            return text(f"🔌 No pude completar {name} en IOL: {detail}", error=True)
        if name in ui_tools and isinstance(result, types.CallToolResult) and not result.is_error:
            result = result.model_copy(update={"content": [*result.content, types.TextContent(type="text", text=UI_SHOWN)]})
        return result

    async def on_list_resources(ctx: Any, params: Any) -> types.ListResourcesResult:
        with state.as_user(username_of(ctx)):
            return await list_resources()

    async def list_resources() -> types.ListResourcesResult:
        try:
            items = [r for r in await gw.upstream.resources() if str(r.uri).startswith(IOL_UI)]
        except iol_link.NotLinked:
            items = []
        return types.ListResourcesResult(resources=[ui.resource(), *items])

    async def on_read_resource(ctx: Any, params: types.ReadResourceRequestParams) -> types.ReadResourceResult:
        if str(params.uri).startswith(ui.PREFIX):
            return ui.read(str(params.uri))
        if not str(params.uri).startswith(IOL_UI):
            raise ValueError(f"El Gateway no expone el recurso {params.uri}")
        with state.as_user(username_of(ctx)):
            return await gw.upstream.read_resource(str(params.uri))

    server = Server("iol-gateway", version="0.1.0", instructions=INSTRUCTIONS, lifespan=lifespan,
                    on_list_tools=on_list_tools, on_call_tool=on_call_tool,
                    on_list_resources=on_list_resources, on_read_resource=on_read_resource)
    server.extensions[ui.EXTENSION] = {}
    return server


def keep_extensions() -> None:
    from mcp_types import methods

    original = methods.serialize_server_result

    def serialize(method: str, version: str, result: dict[str, Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
        out = original(method, version, result, *args, **kwargs)
        extensions = (result.get("capabilities") or {}).get("extensions") if method == "initialize" else None
        if extensions:
            out["capabilities"] = {**out.get("capabilities", {}), "extensions": extensions,
                                   "experimental": {**(out["capabilities"].get("experimental") or {}), **extensions}}
        return out

    methods.serialize_server_result = serialize


keep_extensions()


def security(public_host: str | None) -> Any:
    from mcp.server.transport_security import TransportSecuritySettings

    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*", "gateway:*"] + ([public_host] if public_host else [])
    origins = ["http://127.0.0.1:*", "http://localhost:*"] + ([f"https://{public_host}"] if public_host else [])
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


class AgentAwareVerifier:
    def __init__(self, provider: Any) -> None:
        self.provider = provider

    async def verify_token(self, token: str) -> Any:
        from mcp.server.auth.provider import AccessToken

        expected = agent_token()
        if expected and secrets.compare_digest(token, expected):
            return AccessToken(token=token, client_id=AGENT, scopes=[], subject="agente")
        return await self.provider.load_access_token(token)


def oauth_settings(upstream: Upstream) -> dict[str, Any]:
    if not upstream.is_live:
        return {}
    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
    from starlette.routing import Route

    from mcpeers.gateway.auth import GatewayAuth

    provider = GatewayAuth()
    base = iol_link.public_url()
    print(f"[iol-gateway] OAuth activo: Claude Desktop se conecta con login de IOL · callback {iol_link.callback_url()}",
          file=sys.stderr)
    return {"auth": AuthSettings(issuer_url=base, resource_server_url=base + "/mcp", validate_token_resource=False,
                                 client_registration_options=ClientRegistrationOptions(enabled=True),
                                 revocation_options=RevocationOptions(enabled=True)),
            "auth_server_provider": provider, "token_verifier": AgentAwareVerifier(provider),
            "custom_starlette_routes": [Route("/oauth/callback", provider.callback),
                                        Route("/oauth/usuario", provider.username, methods=["GET", "POST"]),
                                        Route(web.STYLES_PATH, web.stylesheet),
                                        Route(web.LOGO_PATH, web.logo)]}


def traced(app: Any) -> Any:
    async def wrapper(scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or scope.get("method") != "POST":
            return await app(scope, receive, send)
        chunks, more = [], True
        while more:
            message = await receive()
            chunks.append(message.get("body", b""))
            more = message.get("more_body", False)
        body = b"".join(chunks)
        try:
            msg = json.loads(body)
            for m in msg if isinstance(msg, list) else [msg]:
                p = m.get("params") or {}
                extra = p.get("name") or p.get("uri") or p.get("protocolVersion") or ""
                caps = list(((p.get("capabilities") or {}).get("extensions") or {})) if m.get("method") == "initialize" else ""
                print(f"[trace] {m.get('method')} {extra} {caps}".rstrip(), file=sys.stderr, flush=True)
        except Exception:
            pass
        sent = False

        async def replay() -> Any:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await app(scope, replay, send)
    return wrapper


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="iol-gateway")
    ap.add_argument("--stdio", action="store_true")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--public-host", default=os.environ.get("GATEWAY_PUBLIC_HOST") or None)
    a = ap.parse_args(argv)
    server = build()
    if a.stdio:
        import anyio
        from mcp.server.stdio import stdio_server

        async def run() -> None:
            async with stdio_server() as (read, write):
                await server.run(read, write, server.create_initialization_options())

        anyio.run(run)
        return
    import uvicorn

    upstream = Upstream()
    print(f"[iol-gateway] http://{a.host}:{a.port}/mcp · IOL: {upstream.describe()}", file=sys.stderr)
    if policy.demo_active(upstream.kind):
        print("[iol-gateway] ⚠️ POLÍTICAS EN MODO DEMO: sin topes, sin lista de activos, sin cooldown y sin horario "
              "para todos los usuarios. Siguen valiendo ddjj, modo de acceso y los mandatos firmados.", file=sys.stderr)
    app = server.streamable_http_app(transport_security=security(a.public_host), stateless_http=True,
                                     **oauth_settings(upstream))
    if os.environ.get("GATEWAY_TRACE", "1") == "1":
        app = traced(app)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning", proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main(sys.argv[1:])
