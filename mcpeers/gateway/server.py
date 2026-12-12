from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

from mcp import types
from mcp.server.lowlevel import Server

from mcpeers.gateway import audit, context, iol_link, policy, requests, state
from mcpeers.gateway.approval import Asker, Unavailable
from mcpeers.gateway.upstream import Upstream

HIDDEN = {"accept_ddjj", "update_access_mode"}
IOL_UI = "ui://iol/"

INSTRUCTIONS = """\
Sos el asistente de inversiones de una persona con cuenta en InvertirOnline (IOL). Hablás en español rioplatense.
Todo pasa por el IOL Gateway, que aplica las reglas de la persona (policies en Cedar) antes de que algo llegue a IOL.
- Para anticipar si una orden pasa, usá simular_orden. Para ver las reglas, consultar_reglas.
- Para operar en IOL: primero validate_order (te da un validation_id) y después place_order con ese validation_id y
  los mismos datos. En rationale poné el motivo de la persona con sus palabras, o "unspecified".
- Si una orden necesita aprobación, el Gateway se la pide a la persona directamente: vos no podés aprobarla.
- Si algo queda BLOQUEADO, explicá la regla en una línea que empiece con 🛑 y no intentes esquivarla.
- Cuando una orden se ejecuta, contalo en una línea que empiece con ✅.
- Nunca sugieras operar desde la web o la app de IOL: ahí la plata es real. Toda operación pasa por este Gateway.
- Si la cuenta de IOL no está conectada, pedile a la persona que reconecte el conector en Claude Desktop.
- Informás, simulás y explicás: nunca recomiendes comprar o vender. No es asesoramiento financiero (Ley 26.831 / CNV).
"""

_EMPTY = {"type": "object", "properties": {}}
_ORDER = {"type": "object", "properties": {
    "asset": {"type": "string"}, "market": {"type": "string", "enum": ["BCBA", "NYSE", "NASDAQ", "AMEX"]},
    "side": {"type": "string", "enum": ["buy", "sell"]}, "type": {"type": "string", "enum": ["limit", "market"]},
    "settlement_term": {"type": "string", "enum": ["t0", "t1"]}, "quantity": {"type": "number"},
    "amount": {"type": "number"}, "limit_price": {"type": "number"}}, "required": ["asset", "side"]}

OWN_TOOLS = [
    types.Tool(name="consultar_reglas", input_schema=_EMPTY,
               description="Las reglas de la persona (en castellano y en Cedar), sus parámetros y lo operado hoy."),
    types.Tool(name="simular_orden", input_schema=_ORDER,
               description="Dice si una orden pasaría, pediría aprobación o quedaría bloqueada, y por qué. No ejecuta nada."),
    types.Tool(name="revisar_pendientes", input_schema=_EMPTY,
               description="Le muestra a la persona los pedidos que esperan su aprobación; ella decide en un formulario "
                           "que vos no ves. Vos solo informás el resultado."),
    types.Tool(name="verificar_audit", input_schema=_EMPTY,
               description="Verifica que el audit log esté íntegro (cadena de hashes) y muestra las últimas decisiones."),
]
OWN = {t.name for t in OWN_TOOLS}


def text(message: str, data: dict[str, Any] | None = None, error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=message)], structured_content=data,
                                is_error=error)


def as_json(data: dict[str, Any]) -> types.CallToolResult:
    return text(json.dumps(data, ensure_ascii=False, indent=2, default=str), data)


def token_of(ctx: Any) -> Any:
    from mcp.server.auth.middleware.auth_context import get_access_token

    scope = getattr(getattr(ctx, "request", None), "scope", None) or {}
    return getattr(scope.get("user"), "access_token", None) or get_access_token()


def principal(ctx: Any, params: Any, secured: bool = False) -> str:
    token = token_of(ctx)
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
        self.upstream = upstream or Upstream()

    async def decide(self, tool: str, args: dict[str, Any], who: str) -> tuple[policy.Decision, dict[str, Any]]:
        try:
            ctx = await context.build(self.upstream, tool, args, who)
        except Exception as exc:
            return policy.Decision("deny", detail=f"No pude calcular el contexto de la regla: {exc}"), {}
        decision = policy.evaluate(who, tool, ctx)
        if self.upstream.kind == "real" and policy.action_of(tool) in ("order", "operate"):
            if os.environ.get("IOL_LIVE") != "1":
                decision = policy.Decision("deny", detail="[cuenta_real] Operar contra IOL está desactivado en este "
                                                          "Gateway: hace falta IOL_LIVE=1.")
            elif decision.action == "allow" and not ctx.get("aprobada"):
                decision = policy.Decision("ask", detail="[cuenta_real] Con una cuenta de IOL, toda operación "
                                                         "necesita tu aprobación.")
        audit.record("decision", principal=who, tool=tool, args=args, decision=decision.action,
                     reglas=[r.id for r in decision.rules], motivo=decision.reason, monto_ars=ctx.get("monto_ars"))
        return decision, ctx

    async def execute(self, tool: str, args: dict[str, Any], who: str, ctx: dict[str, Any]) -> types.CallToolResult:
        approval = requests.approved_for(tool, args, who)
        if approval:
            requests.consume(approval)
        result = await self.upstream.call(tool, args)
        if tool.startswith("validate_") and not result.is_error:
            blocked = screen_validation(result)
            if blocked:
                return blocked
        if policy.action_of(tool) in ("order", "operate"):
            audit.record("ejecutada" if not result.is_error else "fallida", principal=who, tool=tool, args=args,
                         monto_ars=ctx.get("monto_ars"), aprobacion=approval)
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

    async def settle(self, pid: str, answer: str, tool: str, args: dict[str, Any], who: str) -> types.CallToolResult:
        if answer == "pendiente":
            return text(f"⏳ Pedido {pid}: la persona no respondió; sigue pendiente.", {"pedido": pid}, True)
        requests.resolve(pid, answer, None, "elicitation")
        if answer != "aprobar":
            return text(f"🛑 Pedido {pid}: la persona lo rechazó. No se ejecutó nada.", {"pedido": pid}, True)
        decision, ctx = await self.decide(tool, args, who)
        if decision.action != "allow":
            return text(f"🛑 Aprobado, pero las reglas lo bloquean igual: {decision.reason}", {"pedido": pid}, True)
        result = await self.execute(tool, args, who, ctx)
        result.content.insert(0, types.TextContent(type="text", text=f"✅ Pedido {pid} aprobado por la persona. "))
        return result

    async def review(self, asker: Asker) -> Any:
        items = list(requests.pending().items())
        answers = {}
        for pid, p in items:
            try:
                answers[pid] = await asker.ask("aprobar-" + pid, describe({**p, "id": pid}))
            except Unavailable:
                return text("Este cliente no puede mostrarle el formulario de aprobación a la persona.", error=True)
        if asker.pending:
            return asker.need("revisar")
        lines = []
        for pid, p in items:
            res = await self.settle(pid, answers[pid], p["tool"], p["args"], p["principal"])
            lines.append(" ".join(c.text for c in res.content if c.type == "text")[:400])
        return text("\n\n".join(lines) or "No hay nada pendiente.")

    async def own(self, name: str, args: dict[str, Any], who: str, asker: Asker) -> Any:
        if name == "consultar_reglas":
            today = audit.orders_today(state.now().date())
            return as_json({**policy.summary(), "operado_hoy_ars": sum(float(e.get("monto_ars") or 0) for e in today),
                            "pendientes": len(requests.pending()), "reloj": state.now().isoformat(timespec="minutes")})
        if name == "simular_orden":
            ctx = await context.build(self.upstream, "place_order", args, who)
            d = policy.evaluate(who, "place_order", ctx)
            return as_json({"decision": d.action, "motivo": d.reason, "monto_ars": ctx.get("monto_ars")})
        if name == "revisar_pendientes":
            return await self.review(asker)
        return as_json({**audit.verify(), "ultimas": audit.entries()[-8:]})


def build(upstream: Upstream | None = None) -> Server[Any]:
    gw = Gateway(upstream)

    @asynccontextmanager
    async def lifespan(_server: Any) -> AsyncGenerator[dict[str, Any]]:
        await gw.upstream.start()
        try:
            yield {"gateway": gw}
        finally:
            await gw.upstream.stop()

    async def on_list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        try:
            tools = [t for t in await gw.upstream.tools() if t.name not in HIDDEN]
        except iol_link.NotLinked:
            tools = []
        return types.ListToolsResult(tools=tools + OWN_TOOLS)

    async def on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> Any:
        name, args = params.name, dict(params.arguments or {})
        who, asker = principal(ctx, params, gw.upstream.is_live), Asker(ctx, params)
        if name in OWN:
            return await gw.own(name, args, who, asker)
        if name in HIDDEN:
            reason = ("tiene efecto legal" if name == "accept_ddjj" else "cambia el modo de acceso a tu cuenta de IOL")
            return text(f"🛑 {name} {reason}: ningún agente la llama nunca.", error=True)
        try:
            return await gw.call(name, args, who, asker)
        except iol_link.NotLinked as exc:
            return text(f"🔌 {exc} Reconectá el conector del Gateway en Claude Desktop para volver a loguearte en IOL.",
                        error=True)

    async def on_list_resources(ctx: Any, params: Any) -> types.ListResourcesResult:
        try:
            items = [r for r in await gw.upstream.resources() if str(r.uri).startswith(IOL_UI)]
        except iol_link.NotLinked:
            items = []
        return types.ListResourcesResult(resources=items)

    async def on_read_resource(ctx: Any, params: types.ReadResourceRequestParams) -> types.ReadResourceResult:
        if not str(params.uri).startswith(IOL_UI):
            raise ValueError(f"El Gateway no expone el recurso {params.uri}")
        return await gw.upstream.read_resource(str(params.uri))

    return Server("iol-gateway", version="0.1.0", instructions=INSTRUCTIONS, lifespan=lifespan,
                  on_list_tools=on_list_tools, on_call_tool=on_call_tool,
                  on_list_resources=on_list_resources, on_read_resource=on_read_resource)


def security(public_host: str | None) -> Any:
    from mcp.server.transport_security import TransportSecuritySettings

    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"] + ([public_host] if public_host else [])
    origins = ["http://127.0.0.1:*", "http://localhost:*"] + ([f"https://{public_host}"] if public_host else [])
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins)


def oauth_settings(upstream: Upstream) -> dict[str, Any]:
    if not upstream.is_live:
        return {}
    from mcp.server.auth.provider import ProviderTokenVerifier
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
            "auth_server_provider": provider, "token_verifier": ProviderTokenVerifier(provider),
            "custom_starlette_routes": [Route("/oauth/callback", provider.callback)]}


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
    app = server.streamable_http_app(transport_security=security(a.public_host), **oauth_settings(upstream))
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning", proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main(sys.argv[1:])
