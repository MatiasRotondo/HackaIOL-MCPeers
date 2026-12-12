from __future__ import annotations

import json
import sys

import anyio
from mcp import Client

from mcpeers.mock.server import build


async def probe(url: str | None) -> None:
    target = url or build()
    async with Client(target) as c:
        tools = sorted(t.name for t in (await c.list_tools()).tools)
        print(f"✅ Conectado al mock ({'HTTP ' + url if url else 'en proceso'}): {len(tools)} tools")
        print("   " + ", ".join(tools))
        balance = json.loads((await c.call_tool("get_balance", {})).content[0].text)
        ars = next(x["disponible"] for x in balance["cuentas"] if x["moneda"] == "ARS")
        print(f"✅ get_balance: ARS {ars:,.2f} disponibles [ILUSTRATIVO]")
        quote = json.loads((await c.call_tool("get_asset_quote", {"symbol": "SPY"})).content[0].text)
        print(f"✅ get_asset_quote SPY: {quote['ultimoPrecio']:,.2f} {quote['moneda']}")
        check = json.loads((await c.call_tool("validate_order", {"symbol": "SPY", "side": "buy", "quantity": 1})).content[0].text)
        print(f"✅ validate_order 1 SPY: total {check['total']:,.2f} con costos {check['total_costos']:,.2f}")


def main(argv: list[str]) -> None:
    anyio.run(probe, argv[0] if argv else None)


if __name__ == "__main__":
    main(sys.argv[1:])
