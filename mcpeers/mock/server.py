from __future__ import annotations

import argparse
import datetime as dt
import sys
import uuid
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcpeers.mock import market as mk
from mcpeers.mock import rest

DISCLAIMER = "Datos ILUSTRATIVOS del mock: no es la cuenta real ni el mercado real."


def market_info(symbol: str) -> dict[str, Any]:
    return mk.asset(symbol)


def build(account: mk.Account | None = None) -> MCPServer:
    account = account or mk.Account()
    validations: dict[str, dict[str, Any]] = {}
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
            info = mk.asset(symbol)
            items.append({"simbolo": symbol, "descripcion": info["nombre"], "cantidad": h["cantidad"],
                          "ppc": round(h["ppc"], 2), "ultimoPrecio": info["precio"], "moneda": info["moneda"],
                          "valorizado": mk.amount(symbol, info["precio"], h["cantidad"]),
                          "gananciaPorcentaje": round((info["precio"] / h["ppc"] - 1) * 100, 2) if h["ppc"] else 0.0})
        return {"activos": items, "fuente": DISCLAIMER}

    @mcp.tool(description="Precio actual y caja de puntas de un activo (formato del MCP de IOL).")
    def get_asset_quote(symbol: str, market: str = "BCBA", term: str = "t1") -> dict[str, Any]:
        info = market_info(symbol)
        lot = mk.lot_size(symbol)
        price = account.price_of(symbol)
        bars = mk.history(symbol, mk.today() - dt.timedelta(days=7), mk.today())
        prev = bars[-2]["cierre"] if len(bars) > 1 else price
        money = lambda v: {"currency": info["moneda"], "value": round(v, 2)}
        return {"trade": {"lot_price": money(price), "previous_close_lot_price": money(prev),
                          "variation": round((price / prev - 1) * 100, 4), "units_per_lot": lot,
                          "timestamp": f"{mk.today().isoformat()}T16:59:00-03:00"},
                "bids": [{"side": "BID", "price": round(price * (1 - 0.001 * i), 2), "size": 500.0 * i, "position": i}
                         for i in range(1, 6)],
                "asks": [{"side": "OFFER", "price": round(price * (1 + 0.001 * i), 2), "size": 500.0 * i, "position": i}
                         for i in range(1, 6)],
                "units_per_lot": lot, "unit_price": round(price / lot, 4)}

    @mcp.tool(description="Datos de referencia de un activo: tipo, moneda y descripción.")
    def get_asset_info(symbol: str, market: str = "BCBA") -> dict[str, Any]:
        info = market_info(symbol)
        return {"simbolo": symbol.upper(), "descripcion": info["nombre"], "tipo": info["tipo"], "moneda": info["moneda"],
                "lote": mk.lot_size(symbol)}

    @mcp.tool(description="Velas diarias (apertura, máximo, mínimo, cierre, volumen) entre dos fechas AAAA-MM-DD.")
    def get_price_history(symbol: str, from_date: str, to_date: str, market: str = "BCBA") -> dict[str, Any]:
        start, end = dt.date.fromisoformat(from_date), dt.date.fromisoformat(to_date)
        return {"simbolo": symbol.upper(), "desde": from_date, "hasta": to_date,
                "barras": mk.history(symbol, start, end), "fuente": DISCLAIMER}

    @mcp.tool(description="Cómo puede operar esta conexión sobre la cuenta.")
    def get_access_mode() -> dict[str, Any]:
        return {"mode": "automatic", "saved_mode": "automatic"}

    def order_quantity(asset: str, quantity: float | None, amount: float | None, limit_price: float | None) -> float:
        if quantity:
            return float(quantity)
        if not amount:
            raise ToolError("Either quantity or amount must be provided.")
        unit = (limit_price or account.price_of(asset)) / mk.lot_size(asset)
        return float(int(amount // unit))

    @mcp.tool(description="Valida una orden antes de colocarla. Devuelve un validation_id para place_order.")
    def validate_order(asset: str, market: str, side: str, type: str, settlement_term: str,
                       rationale: str = "unspecified", quantity: float | None = None, amount: float | None = None,
                       limit_price: float | None = None, ddjj_accept_token: str | None = None) -> dict[str, Any]:
        if type == "limit" and not limit_price:
            raise ToolError("limit_price is required for limit orders.")
        check = account.check(asset, side, order_quantity(asset, quantity, amount, limit_price), limit_price)
        if not check["valida"]:
            return {"result": {"valid": False, "messages": check["problemas"]}}
        vid = str(uuid.uuid4())
        validations[vid] = {"asset": asset.upper(), "side": side, "quantity": quantity, "amount": amount,
                            "limit_price": limit_price}
        return {"result": {"status": "validated", "validation_id": vid, "warnings": []}}

    @mcp.tool(description="Coloca una orden validada (SIMULADA en el mock). Requiere el validation_id de validate_order.")
    def place_order(validation_id: str, asset: str, market: str, side: str, type: str, settlement_term: str,
                    rationale: str = "unspecified", quantity: float | None = None, amount: float | None = None,
                    limit_price: float | None = None) -> dict[str, Any]:
        expected = validations.pop(validation_id, None)
        given = {"asset": asset.upper(), "side": side, "quantity": quantity, "amount": amount, "limit_price": limit_price}
        if expected != given:
            raise ToolError("El validation_id no existe o no corresponde a esta orden: validala de nuevo.")
        order = account.place(asset, side, order_quantity(asset, quantity, amount, limit_price), limit_price)
        return {"result": {"status": "executed", "order_id": int(order["order_id"]), "detail": order}}

    @mcp.tool(description="Estado de una orden por su id.")
    def get_order_status(order_id: int) -> dict[str, Any]:
        if str(order_id) not in account.orders:
            raise ToolError(f"No existe la orden {order_id}")
        return account.orders[str(order_id)]

    @mcp.tool(description="Cancela una orden pendiente (en el mock las órdenes se ejecutan al instante).")
    def cancel_order(order_id: int, rationale: str = "unspecified") -> dict[str, Any]:
        if str(order_id) not in account.orders:
            raise ToolError(f"No existe la orden {order_id}")
        raise ToolError(f"La orden {order_id} ya se ejecutó: no se puede cancelar.")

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
