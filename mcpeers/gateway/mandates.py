from __future__ import annotations

import datetime as dt
import secrets
from typing import Any

from mcpeers.gateway import audit, state
from mcpeers.inversiones import strategy as st

SIGNATURES = "firmas.json"
MANDATES = "mandatos.json"
NOTICES = "avisos.json"

PERSON = {"origen": "persona", "mandato_id": "", "mandato_firmado": False, "mandato_vencido": False, "mandato_activos": [],
          "mandato_tope_orden": 0, "mandato_tope_diario": 0, "mandato_monto_dia": 0, "mandato_autonomo": False,
          "mandato_solo_limite": False, "es_limite": False}


def _update(name: str, change: Any) -> Any:
    with state.locked():
        data = state.read(name, {})
        result = change(data)
        state.write(name, data)
    return result


def request_signature(pedido: str, estrategia: dict[str, Any], principal: str, usuario: str | None = None) -> str:
    errors = st.validate(estrategia)
    if errors:
        raise ValueError("Estrategia inválida: " + "; ".join(errors))
    fid = "f-" + secrets.token_hex(3)
    record = {"firma_id": fid, "pedido": pedido, "estrategia": estrategia, "huella": st.digest(estrategia),
              "descripcion": st.describe(estrategia), "principal": principal, "usuario": usuario, "estado": "pendiente",
              "codigo": secrets.token_urlsafe(16), "creado": state.now().isoformat(timespec="seconds")}
    _update(SIGNATURES, lambda d: d.__setitem__(fid, record))
    audit.record("firma_pedida", firma=fid, huella=record["huella"], principal=principal, usuario=usuario)
    return fid


def pending_signatures() -> dict[str, dict[str, Any]]:
    return {k: v for k, v in state.read(SIGNATURES, {}).items() if v["estado"] == "pendiente" and state.visible(v)}


def resolve_signature(fid: str, decision: str, code: str | None, channel: str) -> dict[str, Any] | None:
    def change(data: dict[str, Any]) -> dict[str, Any]:
        record = data.get(fid)
        if not record or record["estado"] != "pendiente" or not state.visible(record):
            raise KeyError(f"No hay una estrategia esperando firma con id {fid}.")
        if code is not None and not secrets.compare_digest(code.encode(), record["codigo"].encode()):
            raise KeyError("El código de firma no es válido.")
        record.update(estado="firmada" if decision == "firmar" else "rechazada", codigo=secrets.token_urlsafe(16),
                      resuelto=state.now().isoformat(timespec="seconds"), canal=channel)
        return dict(record)

    record = _update(SIGNATURES, change)
    if record["estado"] != "firmada":
        audit.record("firma_rechazada", firma=fid, canal=channel)
        return None
    mid = "m-" + secrets.token_hex(3)
    mandate = {"mandato_id": mid, "firma_id": fid, "pedido": record["pedido"], "estrategia": record["estrategia"],
               "huella": record["huella"], "autonoma": bool(record["estrategia"]["mandato"]["autonoma"]),
               "vence": record["estrategia"]["mandato"]["vence"], "firmado": record["resuelto"], "estado": "activo",
               "usuario": record.get("usuario")}
    _update(MANDATES, lambda d: d.__setitem__(mid, mandate))
    audit.record("mandato_firmado", mandato=mid, huella=mandate["huella"], autonoma=mandate["autonoma"], canal=channel,
                 usuario=mandate["usuario"])
    return mandate


DELETED = "borrado"


def all_() -> dict[str, dict[str, Any]]:
    return {k: v for k, v in state.read(MANDATES, {}).items() if state.visible(v) and v["estado"] != DELETED}


def get(mid: str) -> dict[str, Any] | None:
    return all_().get(mid)


def expired(mandate: dict[str, Any], today: dt.date) -> bool:
    try:
        return dt.date.fromisoformat(mandate["vence"]) < today
    except (ValueError, TypeError):
        return True


def active(today: dt.date) -> list[dict[str, Any]]:
    return [m for m in all_().values() if m["estado"] == "activo" and not expired(m, today)]


def pause(ids: list[str]) -> list[str]:
    def change(data: dict[str, Any]) -> list[str]:
        done = [i for i in ids if i in data and data[i]["estado"] == "activo" and state.visible(data[i])]
        for i in done:
            data[i]["estado"] = "pausado"
        return done

    done = _update(MANDATES, change)
    for i in done:
        audit.record("mandato_pausado", mandato=i)
    return done


def delete(ids: list[str]) -> list[str]:
    def change(data: dict[str, Any]) -> list[str]:
        done = [i for i in ids if i in data and data[i]["estado"] != DELETED and state.visible(data[i])]
        for i in done:
            data[i]["estado"] = DELETED
        return done

    done = _update(MANDATES, change)
    for i in done:
        audit.record("mandato_borrado", mandato=i)
    return done


def context(mandate: dict[str, Any] | None, args: dict[str, Any], today: dt.date) -> dict[str, Any]:
    if mandate is None:
        return {**PERSON, "origen": "estrategia"}
    m = mandate["estrategia"]["mandato"]
    spent = sum(float(e.get("monto_ars") or 0) for e in audit.orders_today(today) if e.get("mandato") == mandate["mandato_id"])
    return {"origen": "estrategia", "mandato_id": mandate["mandato_id"], "mandato_firmado": mandate["estado"] == "activo"
            and mandate["huella"] == st.digest(mandate["estrategia"]),
            "mandato_vencido": expired(mandate, today), "mandato_activos": [a.upper() for a in m["activos"]],
            "mandato_tope_orden": int(m["tope_orden_ars"]), "mandato_tope_diario": int(m["tope_diario_ars"]),
            "mandato_monto_dia": round(spent), "mandato_autonomo": bool(m["autonoma"]),
            "mandato_solo_limite": bool(m["solo_limite"]), "es_limite": args.get("type") == "limit"}


def add_notice(mid: str, razones: list[str], grafico: dict[str, Any] | None = None, owner: str | None = None,
               nombre: str | None = None) -> None:
    key = secrets.token_hex(3)
    owner = owner or (get(mid) or {}).get("usuario")
    record = {"mandato_id": mid, "razones": razones, "usuario": owner, "grafico": grafico, "nombre": nombre,
              "creado": state.now().isoformat(timespec="seconds")}
    _update(NOTICES, lambda d: d.__setitem__(key, record))
    audit.record("aviso", mandato=mid, razones=razones, usuario=owner)


def take_notices() -> list[dict[str, Any]]:
    def change(data: dict[str, Any]) -> list[dict[str, Any]]:
        keys = [k for k, v in data.items() if state.visible(v)]
        return [data.pop(k) for k in keys]

    return _update(NOTICES, change)
