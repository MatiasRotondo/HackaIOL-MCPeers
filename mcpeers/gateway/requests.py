from __future__ import annotations

import datetime as dt
import json
import os
import secrets
from typing import Any

from mcpeers.gateway import audit, state

FILE = "pedidos.json"
DEFAULT_TTL = 600
EXPIRED = "vencido"


def fingerprint(tool: str, args: dict[str, Any]) -> str:
    return json.dumps([tool, args], sort_keys=True, ensure_ascii=False)


def raw() -> dict[str, dict[str, Any]]:
    return state.read(FILE, {})


def ttl() -> int:
    try:
        seconds = int(os.environ.get("GATEWAY_PEDIDO_VENCE_SEGUNDOS") or DEFAULT_TTL)
    except ValueError:
        return DEFAULT_TTL
    return seconds if seconds > 0 else DEFAULT_TTL


def minutes() -> str:
    value = ttl() / 60
    return f"{value:g}"


def deadline(p: dict[str, Any]) -> dt.datetime:
    if p.get("vence"):
        return dt.datetime.fromisoformat(p["vence"])
    return dt.datetime.fromisoformat(p["creado"]) + dt.timedelta(seconds=ttl())


def due(p: dict[str, Any]) -> bool:
    return p["estado"] == "pendiente" and state.now() > deadline(p)


def all_() -> dict[str, dict[str, Any]]:
    return {pid: ({**p, "estado": EXPIRED} if due(p) else p) for pid, p in raw().items() if state.visible(p)}


def sweep() -> list[str]:
    with state.locked():
        data = raw()
        expired = [pid for pid, p in data.items() if due(p)]
        for pid in expired:
            data[pid].update(estado=EXPIRED, resuelto=state.now().isoformat(timespec="seconds"), canal="vencimiento")
        if expired:
            state.write(FILE, data)
    for pid in expired:
        audit.record("pedido_vencido", pedido=pid, usuario=data[pid].get("usuario"))
    return expired


def get(pid: str) -> dict[str, Any] | None:
    return all_().get(pid)


def pending() -> dict[str, dict[str, Any]]:
    sweep()
    return {pid: p for pid, p in all_().items() if p["estado"] == "pendiente"}


def create(tool: str, args: dict[str, Any], principal: str, reason: str, **extra: Any) -> str:
    sweep()
    with state.locked():
        data = raw()
        user = state.CURRENT_USER.get()
        for pid, p in data.items():
            if (p["estado"] == "pendiente" and not due(p) and p["huella"] == fingerprint(tool, args) and p["principal"] == principal
                    and p.get("usuario") == user):
                return pid
        pid = secrets.token_hex(3)
        data[pid] = {"tool": tool, "args": args, "principal": principal, "motivo": reason, "estado": "pendiente",
                     "huella": fingerprint(tool, args), "codigo": secrets.token_urlsafe(16),
                     "creado": state.now().isoformat(timespec="seconds"), "usuario": user,
                     "vence": (state.now() + dt.timedelta(seconds=ttl())).isoformat(timespec="seconds"), **extra}
        state.write(FILE, data)
    audit.record("pedido", pedido=pid, tool=tool, args=args, principal=principal, motivo=reason)
    return pid


def resolve(pid: str, decision: str, code: str | None, channel: str) -> dict[str, Any]:
    sweep()
    with state.locked():
        data = raw()
        p = data.get(pid)
        if p and p["estado"] == EXPIRED and state.visible(p):
            raise KeyError(f"El pedido {pid} venció: pasaron más de {minutes()} minutos sin respuesta. "
                           "Si todavía lo querés, pedilo de nuevo.")
        if not p or p["estado"] != "pendiente" or not state.visible(p):
            raise KeyError(f"No hay un pedido pendiente con id {pid}.")
        if code is not None and not secrets.compare_digest(code.encode(), p["codigo"].encode()):
            raise KeyError("El código de aprobación no es válido.")
        p.update(estado="aprobado" if decision == "aprobar" else "rechazado", codigo=secrets.token_urlsafe(16),
                 resuelto=state.now().isoformat(timespec="seconds"), canal=channel)
        state.write(FILE, data)
    audit.record("decision_humana", pedido=pid, decision=p["estado"], canal=channel)
    return p


def approved_for(tool: str, args: dict[str, Any], principal: str) -> str | None:
    for pid, p in all_().items():
        if p["estado"] == "aprobado" and p["huella"] == fingerprint(tool, args) and p["principal"] == principal:
            return pid
    return None


def consume(pid: str) -> None:
    with state.locked():
        data = raw()
        if data.get(pid, {}).get("estado") != "aprobado":
            raise KeyError(f"La aprobación {pid} ya se usó.")
        data[pid]["estado"] = "usado"
        state.write(FILE, data)
