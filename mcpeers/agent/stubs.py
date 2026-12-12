from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Any

import uvicorn
from mcp.server.mcpserver import MCPServer

STRATEGY = {"nombre": "SPY en baja", "activo": "SPY", "mercado": "BCBA", "lado": "buy", "dia_semana": None,
            "condiciones": [], "monto": {"tipo": "cantidad", "valor": 1},
            "mandato": {"activos": ["SPY"], "tope_orden_ars": 150000, "tope_diario_ars": 300000, "solo_limite": True,
                        "vence": "2027-03-31", "autonoma": True}, "supuestos": []}


def gateway() -> MCPServer:
    mcp = MCPServer("gateway-stub")

    @mcp.tool()
    def mandatos_vigentes() -> dict[str, Any]:
        return {"mandatos": [{"mandato_id": "m1", "estrategia": STRATEGY, "huella": "h1", "autonoma": True,
                              "vence": "2027-03-31", "firmado": True}]}

    @mcp.tool()
    def get_asset_quote(symbol: str, market: str = "BCBA", term: str = "t1") -> dict[str, Any]:
        return {"symbol": symbol, "last": 100.0}

    @mcp.tool()
    def pedir_firma(pedido: str, estrategia: dict[str, Any]) -> dict[str, Any]:
        return {"firma_id": "firma-demo"}

    @mcp.tool()
    def orden_de_estrategia(mandato_id: str, orden: dict[str, Any], razones: list[str]) -> dict[str, Any]:
        return {"resultado": "pendiente", "detalle": "stub: no se ejecutó nada", "pedido": None}

    @mcp.tool()
    def avisar(mandato_id: str, razones: list[str]) -> dict[str, Any]:
        return {"ok": True}

    return mcp


def inversiones() -> MCPServer:
    mcp = MCPServer("inversiones-stub")

    @mcp.tool()
    def schema_estrategia() -> dict[str, Any]:
        return {"type": "object"}

    @mcp.tool()
    def validar_estrategia(estrategia: dict[str, Any]) -> dict[str, Any]:
        return {"valida": True, "errores": [], "descripcion": ["stub"]}

    @mcp.tool()
    def datos_necesarios(estrategia: dict[str, Any], hoy: str) -> dict[str, Any]:
        return {"llamadas": [{"tool": "get_asset_quote", "args": {"symbol": estrategia["activo"], "market": "BCBA"}}]}

    @mcp.tool()
    def evaluar_estrategia(estrategia: dict[str, Any], datos: dict[str, Any], hoy: str) -> dict[str, Any]:
        order = {"asset": estrategia["activo"], "market": "BCBA", "side": "buy", "type": "limit",
                 "settlement_term": "t1", "quantity": 1, "limit_price": 100.0}
        return {"dispara": True, "razones": ["stub: siempre se cumple"], "orden": order, "nota": ""}

    return mcp


async def serve() -> None:
    servers = [uvicorn.Server(uvicorn.Config(gateway().streamable_http_app(), port=8766, log_level="warning")),
               uvicorn.Server(uvicorn.Config(inversiones().streamable_http_app(), port=8769, log_level="warning"))]
    print("[stubs] Gateway :8766 · Inversiones :8769 (datos de mentira)", file=sys.stderr, flush=True)
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    argparse.ArgumentParser(prog="mcpeers.agent.stubs").parse_args()
    asyncio.run(serve())
