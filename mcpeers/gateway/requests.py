from __future__ import annotations

import json
import secrets
from typing import Any

from mcpeers.gateway import audit, state

FILE = "pedidos.json"


def fingerprint(tool: str, args: dict[str, Any]) -> str:
    return json.dumps([tool, args], sort_keys=True, ensure_ascii=False)


def raw() -> dict[str, dict[str, Any]]:
    return state.read(FILE, {})


def all_() -> dict[str, dict[str, Any]]:
    return {pid: p for pid, p in raw().items() if state.visible(p)}


def get(pid: str) -> dict[str, Any] | None:
    return all_().get(pid)


def pending() -> dict[str, dict[str, Any]]:
    return {pid: p for pid, p in all_().items() if p["estado"] == "pendiente"}


def create(tool: str, args: dict[str, Any], principal: str, reason: str, **extra: Any) -> str:
    with state.locked():
        data = raw()
        user = state.CURRENT_USER.get()
        for pid, p in data.items():
            if (p["estado"] == "pendiente" and p["huella"] == fingerprint(tool, args) and p["principal"] == principal
                    and p.get("usuario") == user):
                return pid
        pid = secrets.token_hex(3)
        data[pid] = {"tool": tool, "args": args, "principal": principal, "motivo": reason, "estado": "pendiente",
                     "huella": fingerprint(tool, args), "codigo": secrets.token_urlsafe(16),
                     "creado": state.now().isoformat(timespec="seconds"), "usuario": user, **extra}
        state.write(FILE, data)
    audit.record("pedido", pedido=pid, tool=tool, args=args, principal=principal, motivo=reason)
    return pid


def resolve(pid: str, decision: str, code: str | None, channel: str) -> dict[str, Any]:
    with state.locked():
        data = raw()
        p = data.get(pid)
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
