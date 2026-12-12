from __future__ import annotations

import argparse
import datetime as dt
import sys
from typing import Any

from mcp.server.mcpserver import MCPServer

from mcpeers.mock import market, rest

DISCLAIMER = "Datos ILUSTRATIVOS del mock: no es la cuenta real ni el mercado real."


def build(account: market.Account | None = None) -> MCPServer:
    account = account or market.Account()
    mcp = MCPServer("iol-mock", version="0.1.0",
                    instructions="Mock del MCP de IOL para desarrollar sin plata real. " + DISCLAIMER)

    @mcp.tool(description="Saldo de la cuenta por moneda y plazo de liquidación.")
    def get_balance() -> dict[str, Any]:
        return {"cuentas": [{"moneda": currency, "disponible": round(amount, 2),
                             "saldos": [{"liquidacion": term, "disponible": round(amount, 2) if term == "T0" else 0.0}
                                        for term in ("T0", "T1", "T2", "T3")]}
                            for currency, amount in account.cash.items()],
                "fuente": DISCLAIMER}

    @mcp.tool(description="Tenencias de la cuenta con precio promedio de compra y valuación.")
    def get_portfolio() -> dict[str, Any]:
        items = []
        for symbol, h in account.holdings.items():
            info = market.asset(symbol)
            items.append({"simbolo": symbol, "descripcion": info["nombre"], "cantidad": h["cantidad"],
                          "ppc": round(h["ppc"], 2), "ultimoPrecio": info["precio"], "moneda": info["moneda"],
                          "valorizado": market.amount(symbol, info["precio"], h["cantidad"]),
                          "gananciaPorcentaje": round((info["precio"] / h["ppc"] - 1) * 100, 2) if h["ppc"] else 0.0})
        return {"activos": items, "fuente": DISCLAIMER}

    @mcp.tool(description="Cotización actual de un activo, con caja de puntas.")
    def get_asset_quote(symbol: str) -> dict[str, Any]:
        info = market.asset(symbol)
        bars = market.history(symbol, market.today() - dt.timedelta(days=7), market.today())
        prev = bars[-2]["cierre"] if len(bars) > 1 else info["precio"]
        price = info["precio"]
        return {"simbolo": symbol.upper(), "descripcion": info["nombre"], "tipo": info["tipo"], "moneda": info["moneda"],
                "ultimoPrecio": price, "variacion": round((price / prev - 1) * 100, 2),
                "puntas": {"compra": round(price * 0.9985, 2), "venta": round(price * 1.0015, 2)},
                "fecha": market.today().isoformat(), "mercado": "cerrado", "fuente": DISCLAIMER}

    @mcp.tool(description="Datos de referencia de un activo: tipo, moneda y descripción.")
    def get_asset_info(symbol: str) -> dict[str, Any]:
        info = market.asset(symbol)
        return {"simbolo": symbol.upper(), "descripcion": info["nombre"], "tipo": info["tipo"], "moneda": info["moneda"],
                "lote": market.lot_size(symbol)}

    @mcp.tool(description="Velas diarias (apertura, máximo, mínimo, cierre, volumen) entre dos fechas AAAA-MM-DD.")
    def get_price_history(symbol: str, from_date: str, to_date: str) -> dict[str, Any]:
        start, end = dt.date.fromisoformat(from_date), dt.date.fromisoformat(to_date)
        return {"simbolo": symbol.upper(), "desde": from_date, "hasta": to_date,
                "barras": market.history(symbol, start, end), "fuente": DISCLAIMER}

    @mcp.tool(description="Valida una orden sin ejecutarla: monto, comisiones, impuestos y si alcanza el saldo.")
    def validate_order(symbol: str, side: str, quantity: float, price: float | None = None) -> dict[str, Any]:
        return account.check(symbol, side, quantity, price)

    @mcp.tool(description="Coloca una orden de compra o venta (SIMULADA en el mock).")
    def place_order(symbol: str, side: str, quantity: float, price: float | None = None) -> dict[str, Any]:
        return account.place(symbol, side, quantity, price)

    @mcp.tool(description="Estado de una orden por su id.")
    def get_order_status(order_id: str) -> dict[str, Any]:
        if order_id not in account.orders:
            raise ToolError(f"No existe la orden {order_id}")
        return account.orders[order_id]

    rest.register(mcp, account)
    return mcp


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="iol-mock")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--stdio", action="store_true")
    a = ap.parse_args(argv)
    server = build()
    if a.stdio:
        server.run()
        return
    print(f"[iol-mock] MCP en http://127.0.0.1:{a.port}/mcp", file=sys.stderr)
    print(f"[iol-mock] API REST en http://127.0.0.1:{a.port}{rest.PREFIX}", file=sys.stderr)
    server.run(transport="streamable-http", host="127.0.0.1", port=a.port)


if __name__ == "__main__":
    main(sys.argv[1:])
