from __future__ import annotations

import json
from typing import Any

import anthropic

from mcpeers.agent import clients

MODEL = "claude-sonnet-5-5"
BETAS = ["server-side-fallback-2026-07-01"]

SYSTEM = """\
Convertís el pedido de una persona con cuenta en InvertirOnline en estrategias de inversión estructuradas.
- Una estrategia opera un solo activo. Si el pedido nombra varios activos, devolvé una estrategia por activo.
- Para operar varios días, usá "dias_semana" (0 = lunes ... 6 = domingo) y dejá "dia_semana" en null. Para un solo día, usá "dia_semana".
- "activo" y "mandato.activos" llevan el símbolo tal como cotiza en IOL, en mayúsculas (por ejemplo SPY, AAPL), no el nombre
  que usó la persona. "activo" tiene que estar entre "mandato.activos".
- Completá solo lo que el pedido dice o implica. Nunca inventes días, condiciones, montos ni topes. Lo que asumas va en
  "supuestos", en castellano rioplatense y en una línea cada uno.
- Si falta un dato esencial (cuándo operar: algún día o alguna condición; qué activo; cuánto), devolvé "estrategias" vacío y
  escribí en "pregunta" una sola pregunta clara y breve para la persona.
- Si el pedido pide algo que una estrategia no puede expresar (por ejemplo un tope total acumulado), no lo ignores en
  silencio: dejalo escrito en "supuestos" y usá el tope más cercano.
- Los campos que no aplican a una condición van en null.
- Los números y las reglas las calcula el código: vos solo interpretás, no recomendás ni opinás sobre si conviene.
- Si el pedido no indica tope, vencimiento o autonomía, elegí lo más conservador (autonoma=false, solo_limite=true) y anotalo
  en "supuestos".
- Usá la fecha de hoy para resolver vencimientos relativos."""

REPAIR = ("La validación rechazó lo que devolviste: {errors}. Corregí solo eso, sin inventar condiciones, días, montos ni "
          "topes que el pedido no diga. Si el pedido realmente no trae el dato, devolvé \"estrategias\" vacío y hacele una "
          "pregunta a la persona en \"pregunta\".")

QUESTIONS = (
    ("hace falta al menos una condición o un día",
     "¿Cuándo querés que opere? Decime uno o más días de la semana (por ejemplo, \"los lunes\") o una condición "
     "(por ejemplo, \"si SPY cae más de 5% en la semana\")."),
    ("el activo de la estrategia tiene que estar entre los activos del mandato",
     "¿Qué activo querés operar? Decime el símbolo tal como cotiza en IOL (por ejemplo, SPY o AAPL)."),
    ("monto inválido", "¿Cuánto querés operar? Decime un monto en pesos, una cantidad o un porcentaje de tu saldo."),
    ("el mandato necesita un tope por orden", "¿Cuál es el máximo en pesos que querés que se gaste por orden?"),
)


class Refused(RuntimeError):
    pass


class NeedsInfo(Exception):
    def __init__(self, question: str) -> None:
        super().__init__(question)
        self.question = question


def client() -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic()


def output_schema(strategy_schema: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": ["pregunta", "estrategias"],
            "properties": {"pregunta": {"type": ["string", "null"]},
                           "estrategias": {"type": "array", "items": strategy_schema}}}


def question_for(errors: list[str]) -> str:
    asked = [q for key, q in QUESTIONS if any(key in e for e in errors)]
    if asked:
        return " ".join(asked)
    return "No pude armar la estrategia con lo que me contaste (" + "; ".join(errors) + "). ¿Me lo podés precisar?"


def prompt(data: dict[str, Any]) -> str:
    parts = [f"Hoy es {data['hoy']}.", f"Pedido de la persona: {data['pedido']}"]
    if data.get("anterior"):
        parts.append("Estrategia anterior:\n" + json.dumps(data["anterior"], ensure_ascii=False))
    if data.get("correccion"):
        parts.append(f"Corrección: {data['correccion']}\nDevolvé las estrategias completas corregidas.")
    return "\n\n".join(parts)


async def ask_model(data: dict[str, Any], schema: dict[str, Any],
                    llm: anthropic.AsyncAnthropic | None = None) -> dict[str, Any]:
    llm = llm or client()
    response = await llm.beta.messages.create(
        model=MODEL, max_tokens=8192, system=SYSTEM, messages=[{"role": "user", "content": prompt(data)}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": output_schema(schema)}},
        betas=BETAS, fallbacks="default")
    if response.stop_reason == "refusal":
        raise Refused("El modelo no pudo interpretar el pedido.")
    text = "".join(block.text for block in response.content if block.type == "text")
    return json.loads(text)


async def validate_all(strategies: list[dict[str, Any]], inversiones: clients.Remote) -> tuple[list[dict[str, Any]], list[str]]:
    verdicts, errors = [], []
    for strategy in strategies:
        verdict = await inversiones.call("validar_estrategia", {"estrategia": strategy})
        verdicts.append(verdict)
        if not verdict.get("valida"):
            errors += [f"{strategy.get('nombre', 'estrategia')}: {e}" for e in verdict.get("errores", [])]
    return verdicts, errors


async def interpret(data: dict[str, Any], gateway: clients.Remote, inversiones: clients.Remote,
                    llm: anthropic.AsyncAnthropic | None = None, retries: int = 3) -> dict[str, Any]:
    if not data.get("pedido"):
        raise ValueError("falta el pedido")
    data = {**data, "hoy": data.get("hoy") or ""}
    schema = await inversiones.call("schema_estrategia", {})
    result = await ask_model(data, schema, llm)
    strategies = result.get("estrategias") or []
    if result.get("pregunta") or not strategies:
        raise NeedsInfo(result.get("pregunta") or "¿Qué querés que haga y cuándo? Contame el activo, cuánto y cuándo operar.")
    verdicts, errors = await validate_all(strategies, inversiones)
    if errors:
        fix = REPAIR.format(errors="; ".join(errors))
        again = {**data, "anterior": strategies, "correccion": " ".join(filter(None, [data.get("correccion"), fix]))}
        result = await ask_model(again, schema, llm)
        strategies = result.get("estrategias") or []
        if result.get("pregunta") or not strategies:
            raise NeedsInfo(result.get("pregunta") or question_for(errors))
        verdicts, errors = await validate_all(strategies, inversiones)
    if errors:
        raise NeedsInfo(question_for(errors))
    signatures = []
    for strategy in strategies:
        signing = await gateway.call("pedir_firma", {"pedido": data["pedido"], "estrategia": strategy,
                                                     "usuario": data.get("usuario")}, retries=retries)
        signatures.append(signing.get("firma_id"))
    return {"estrategias": strategies, "firmas": [{"firma_id": f, "descripcion": v.get("descripcion", [])}
                                                  for f, v in zip(signatures, verdicts)]}
