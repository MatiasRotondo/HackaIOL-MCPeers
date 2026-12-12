from __future__ import annotations

import json
import os
from typing import Any

import anthropic

from mcpeers.agent import clients

MODEL = "claude-sonnet-5-5"
BETAS = ["server-side-fallback-2026-07-01"]

SYSTEM = """\
Convertís el pedido de una persona con cuenta en InvertirOnline en una estrategia de inversión estructurada.
- Completá solo lo que el pedido dice o implica. Lo que asumas va en "supuestos", en castellano rioplatense y en una línea cada uno.
- Los campos que no aplican a una condición van en null.
- Los números y las reglas las calcula el código: vos solo interpretás, no recomendás ni opinás sobre si conviene.
- Si el pedido no indica tope, vencimiento o autonomía, elegí lo más conservador (autonoma=false, solo_limite=true) y anotalo en "supuestos".
- Usá la fecha de hoy para resolver vencimientos relativos."""


class Refused(RuntimeError):
    pass


def client() -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic()


def prompt(data: dict[str, Any]) -> str:
    parts = [f"Hoy es {data['hoy']}.", f"Pedido de la persona: {data['pedido']}"]
    if data.get("anterior"):
        parts.append("Estrategia anterior:\n" + json.dumps(data["anterior"], ensure_ascii=False))
    if data.get("correccion"):
        parts.append(f"La persona pide corregirla así: {data['correccion']}\nDevolvé la estrategia completa corregida.")
    return "\n\n".join(parts)


async def ask_model(data: dict[str, Any], schema: dict[str, Any], llm: anthropic.AsyncAnthropic | None = None) -> dict[str, Any]:
    llm = llm or client()
    response = await llm.beta.messages.create(
        model=MODEL, max_tokens=4096, system=SYSTEM, messages=[{"role": "user", "content": prompt(data)}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
        betas=BETAS, fallbacks="default")
    if response.stop_reason == "refusal":
        raise Refused("El modelo no pudo interpretar el pedido.")
    text = "".join(block.text for block in response.content if block.type == "text")
    return json.loads(text)


async def interpret(data: dict[str, Any], gateway: clients.Remote, inversiones: clients.Remote,
                    llm: anthropic.AsyncAnthropic | None = None, retries: int = 3) -> dict[str, Any]:
    if not data.get("pedido"):
        raise ValueError("falta el pedido")
    data = {**data, "hoy": data.get("hoy") or ""}
    schema = await inversiones.call("schema_estrategia", {})
    strategy = await ask_model(data, schema, llm)
    verdict = await inversiones.call("validar_estrategia", {"estrategia": strategy})
    if not verdict.get("valida"):
        raise ValueError("estrategia inválida: " + "; ".join(verdict.get("errores", [])))
    signing = await gateway.call("pedir_firma", {"pedido": data["pedido"], "estrategia": strategy,
                                                       "usuario": data.get("usuario")}, retries=retries)
    return {"estrategia": strategy, "descripcion": verdict.get("descripcion", []), "firma_id": signing.get("firma_id")}
