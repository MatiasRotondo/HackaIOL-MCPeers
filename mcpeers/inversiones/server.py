from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcpeers.inversiones import grafico, signals
from mcpeers.inversiones import strategy as st

INSTRUCTIONS = """\
MCP de inversiones del agente: el modelo de estrategia, su validación, qué datos hacen falta para evaluarla y la
evaluación. No tiene acceso a IOL: los datos se los pasa el agente, que los pide al IOL Gateway.
"""


def folder() -> Path:
    path = Path(os.environ.get("INVERSIONES_STATE") or Path(__file__).resolve().parents[2] / "state" / "inversiones")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _drafts() -> dict[str, Any]:
    path = folder() / "borradores.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save_drafts(data: dict[str, Any]) -> None:
    path = folder() / "borradores.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _day(value: str | None) -> dt.date:
    return dt.date.fromisoformat(value) if value else dt.date.today()


def _checked(strategy: dict[str, Any]) -> dict[str, Any]:
    errors = st.validate(strategy)
    if errors:
        raise ToolError("Estrategia inválida: " + "; ".join(errors))
    return strategy


def build() -> MCPServer:
    mcp = MCPServer("mcp-inversiones", version="0.1.0", instructions=INSTRUCTIONS)

    @mcp.tool(description="El JSON Schema de una estrategia, para pedirle a Sonnet una salida estructurada.")
    def schema_estrategia() -> dict[str, Any]:
        return st.SCHEMA

    @mcp.tool(description="Valida una estrategia y la describe en castellano, con su huella.")
    def validar_estrategia(estrategia: dict[str, Any]) -> dict[str, Any]:
        errors = st.validate(estrategia)
        return {"valida": not errors, "errores": errors, "descripcion": [] if errors else st.describe(estrategia),
                "huella": None if errors else st.digest(estrategia)}

    @mcp.tool(description="Qué lecturas hay que pedirle al IOL Gateway para evaluar la estrategia hoy.")
    def datos_necesarios(estrategia: dict[str, Any], hoy: str | None = None) -> dict[str, Any]:
        return {"llamadas": signals.needed(_checked(estrategia), _day(hoy))}

    @mcp.tool(description="Evalúa la estrategia con los datos que trajo el agente (clave: el campo clave de "
                          "datos_necesarios). Devuelve si dispara, las razones y la orden a pedir.")
    def evaluar_estrategia(estrategia: dict[str, Any], datos: dict[str, Any], hoy: str | None = None) -> dict[str, Any]:
        result = signals.evaluate(_checked(estrategia), signals.normalize(datos), _day(hoy))
        return {"dispara": result.fires, "razones": result.reasons, "orden": result.order, "nota": result.note}

    @mcp.tool(description="Qué lecturas hay que pedirle al IOL Gateway para armar el gráfico de un aviso: cotización, "
                          "historial del activo y cartera.")
    def datos_grafico(estrategia: dict[str, Any], hoy: str | None = None) -> dict[str, Any]:
        return {"llamadas": grafico.needed(_checked(estrategia), _day(hoy))}

    @mcp.tool(description="Arma los datos del gráfico de un aviso (serie de precio, referencias y métricas) con las "
                          "lecturas de datos_grafico. Los números los calcula el código. Devuelve grafico: null si no "
                          "alcanzan los datos.")
    def armar_grafico(estrategia: dict[str, Any], datos: dict[str, Any], hoy: str | None = None) -> dict[str, Any]:
        return {"grafico": grafico.build(_checked(estrategia), datos, _day(hoy))}

    @mcp.tool(description="Guarda una estrategia como borrador del agente. Lo que rige es lo que la persona firma en "
                          "el Gateway.")
    def guardar_borrador(pedido: str, estrategia: dict[str, Any]) -> dict[str, Any]:
        _checked(estrategia)
        data = _drafts()
        sid = "b-" + secrets.token_hex(3)
        data[sid] = {"id": sid, "pedido": pedido, "estrategia": estrategia, "huella": st.digest(estrategia),
                     "creado": dt.datetime.now().isoformat(timespec="seconds")}
        _save_drafts(data)
        return {"id": sid, "huella": st.digest(estrategia), "descripcion": st.describe(estrategia)}

    @mcp.tool(description="Los borradores de estrategias del agente.")
    def listar_estrategias() -> dict[str, Any]:
        return {"borradores": [{"id": d["id"], "pedido": d["pedido"], "descripcion": st.describe(d["estrategia"]),
                                "huella": d["huella"]} for d in _drafts().values()]}

    return mcp


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="mcp-inversiones")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8769)
    a = ap.parse_args(argv)
    print(f"[mcp-inversiones] http://{a.host}:{a.port}/mcp", file=sys.stderr)
    build().run(transport="streamable-http", host=a.host, port=a.port)


if __name__ == "__main__":
    main(sys.argv[1:])
