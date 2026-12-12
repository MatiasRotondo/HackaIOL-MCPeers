from __future__ import annotations

import hashlib
import json
from typing import Any

CONDITIONS = ("variacion_semanal", "media_movil", "variacion_desde_compra", "brecha_dolar_implicito")
AMOUNTS = ("pct_saldo", "cantidad", "ars")
WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábados", "domingos")

OPTIONAL = ("dias_semana",)

_NULLABLE_STR = {"type": ["string", "null"]}
_NULLABLE_NUM = {"type": ["number", "null"]}

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["nombre", "activo", "mercado", "lado", "dia_semana", "dias_semana", "condiciones", "monto", "mandato",
                 "supuestos"],
    "properties": {
        "nombre": {"type": "string"},
        "activo": {"type": "string"},
        "mercado": {"type": "string", "enum": ["BCBA", "NYSE", "NASDAQ", "AMEX"]},
        "lado": {"type": "string", "enum": ["buy", "sell"]},
        "dia_semana": {"type": ["integer", "null"]},
        "dias_semana": {"type": "array", "items": {"type": "integer"}},
        "condiciones": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["tipo", "activo", "operador", "umbral_pct", "semanas", "par", "contra_activo", "contra_par"],
            "properties": {
                "tipo": {"type": "string", "enum": list(CONDITIONS)},
                "activo": {"type": "string"},
                "operador": {"type": "string", "enum": ["mayor", "menor"]},
                "umbral_pct": _NULLABLE_NUM,
                "semanas": {"type": ["integer", "null"]},
                "par": _NULLABLE_STR,
                "contra_activo": _NULLABLE_STR,
                "contra_par": _NULLABLE_STR,
            }}},
        "monto": {"type": "object", "additionalProperties": False, "required": ["tipo", "valor"],
                  "properties": {"tipo": {"type": "string", "enum": list(AMOUNTS)}, "valor": {"type": "number"}}},
        "mandato": {"type": "object", "additionalProperties": False,
                    "required": ["activos", "tope_orden_ars", "tope_diario_ars", "solo_limite", "vence", "autonoma"],
                    "properties": {"activos": {"type": "array", "items": {"type": "string"}},
                                   "tope_orden_ars": {"type": "number"}, "tope_diario_ars": {"type": "number"},
                                   "solo_limite": {"type": "boolean"}, "vence": {"type": "string"},
                                   "autonoma": {"type": "boolean"}}},
        "supuestos": {"type": "array", "items": {"type": "string"}},
    },
}


def days_of(strategy: dict[str, Any]) -> list[int]:
    days = set(strategy.get("dias_semana") or [])
    if strategy.get("dia_semana") is not None:
        days.add(int(strategy["dia_semana"]))
    return sorted(days)


def canonical(strategy: dict[str, Any]) -> str:
    body = {k: v for k, v in strategy.items() if k != "supuestos"}
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(strategy: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(strategy).encode()).hexdigest()


def validate(strategy: Any) -> list[str]:
    if not isinstance(strategy, dict):
        return ["la estrategia tiene que ser un objeto"]
    missing = [k for k in SCHEMA["required"] if k not in strategy and k not in OPTIONAL]
    if missing:
        return [f"faltan campos: {', '.join(missing)}"]
    errors = []
    if strategy["lado"] not in ("buy", "sell"):
        errors.append("lado inválido: buy o sell")
    if any(not isinstance(d, int) or isinstance(d, bool) or not 0 <= d <= 6
           for d in [*(strategy.get("dias_semana") or []), *([strategy["dia_semana"]] if strategy["dia_semana"] is not None else [])]):
        errors.append("los días de la semana van de 0 (lunes) a 6 (domingo)")
        return errors
    if not strategy["condiciones"] and not days_of(strategy):
        errors.append("hace falta al menos una condición o un día de la semana")
    for c in strategy["condiciones"]:
        if c.get("tipo") not in CONDITIONS:
            errors.append(f"condición desconocida: {c.get('tipo')}")
        elif c["tipo"] == "media_movil" and not c.get("semanas"):
            errors.append("media_movil necesita semanas")
        elif c["tipo"] in ("variacion_semanal", "variacion_desde_compra") and c.get("umbral_pct") is None:
            errors.append(f"{c['tipo']} necesita umbral_pct")
        elif c["tipo"] == "brecha_dolar_implicito" and not (c.get("par") and c.get("contra_activo") and c.get("contra_par")):
            errors.append("brecha_dolar_implicito necesita par, contra_activo y contra_par")
        if c.get("operador") not in ("mayor", "menor"):
            errors.append("operador inválido: mayor o menor")
    if strategy["monto"].get("tipo") not in AMOUNTS or float(strategy["monto"].get("valor") or 0) <= 0:
        errors.append("monto inválido")
    mandate = strategy["mandato"]
    if strategy["activo"].upper() not in [a.upper() for a in mandate.get("activos", [])]:
        errors.append("el activo de la estrategia tiene que estar entre los activos del mandato")
    if float(mandate.get("tope_orden_ars") or 0) <= 0:
        errors.append("el mandato necesita un tope por orden")
    return errors


def _pct(x: float) -> str:
    return f"{x:g} %".replace(".", ",")


def _ars(x: float) -> str:
    return "$" + f"{x:,.0f}".replace(",", ".")


def describe_condition(c: dict[str, Any]) -> str:
    above = c["operador"] == "mayor"
    if c["tipo"] == "variacion_semanal":
        word = "subió más de" if above else "cayó más de" if c["umbral_pct"] else ""
        if not c["umbral_pct"]:
            return f"{c['activo']} cerró la semana anterior en {'positivo' if above else 'negativo'}"
        return f"{c['activo']} {word} {_pct(abs(c['umbral_pct']))} la semana anterior"
    if c["tipo"] == "media_movil":
        return f"{c['activo']} está {'por encima' if above else 'por debajo'} de su media de {c['semanas']} semanas"
    if c["tipo"] == "variacion_desde_compra":
        return f"{c['activo']} {'subió' if above else 'bajó'} más de {_pct(abs(c['umbral_pct'] or 0))} desde que lo compraste"
    return (f"el dólar implícito de {c['activo']}/{c['par']} está {'más de' if above else 'menos de'} "
            f"{_pct(c['umbral_pct'] or 0)} {'por encima' if above else 'por debajo'} del de {c['contra_activo']}/{c['contra_par']}")


def describe(strategy: dict[str, Any]) -> list[str]:
    side = "comprar" if strategy["lado"] == "buy" else "vender"
    amount = strategy["monto"]
    how = {"pct_saldo": f"el {_pct(amount['valor'])} del saldo disponible", "cantidad": f"{amount['valor']:g} " + ("unidad" if amount["valor"] == 1 else "unidades"),
           "ars": f"{_ars(amount['valor'])}"}[amount["tipo"]]
    names = [WEEKDAYS[d] for d in days_of(strategy)]
    when = ("Los " + (", ".join(names[:-1]) + " y " + names[-1] if len(names) > 1 else names[0])) if names \
        else "Cuando se cumpla"
    lines = [f"{when}: {side} {strategy['activo']} por {how}"]
    if strategy["condiciones"]:
        lines.append("Solo si: " + " y ".join(describe_condition(c) for c in strategy["condiciones"]))
    m = strategy["mandato"]
    lines.append(f"Activos permitidos: {', '.join(m['activos'])}")
    lines.append(f"Tope por orden: {_ars(m['tope_orden_ars'])} · por día: {_ars(m['tope_diario_ars'])}")
    lines.append(("Solo órdenes límite · " if m["solo_limite"] else "") + f"Vence el {m['vence']}")
    lines.append("Autónoma: opera sola dentro de este mandato" if m["autonoma"] else "Manual: cada orden te pide tu OK (por Telegram o en la tarjeta)")
    return lines
