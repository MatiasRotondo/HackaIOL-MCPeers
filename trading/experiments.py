from __future__ import annotations

import json

import anyio

from trading.env import load_env


def show(label: str, data: object) -> None:
    print(f"--- {label}: {json.dumps(data, ensure_ascii=False, default=str)[:1200]}")


async def step(b, label: str, symbol: str, side: str, qty: float, price: float | None) -> None:
    from mcpeers.iol.api import IOLApiError
    try:
        r = await b.order(symbol, side, qty, price, reason=f"experimento: {label}")
        show(f"{label} create", r)
        oid = str(r.get("order_id"))
        show(f"{label} operation", await b.wait_order(oid, timeout=8))
    except IOLApiError as e:
        show(f"{label} ERROR", {"status": e.status, "code": e.code, "message": e.message, "details": e.details})


async def main() -> None:
    load_env()
    from mcpeers.iol.api import IOLApi
    from trading.broker import Broker

    async with IOLApi("real") as api:
        b = Broker(api)
        show("cash", await b.cash())
        g = await b.book("GGAL")
        await step(b, "1 compra GGAL al ask", "GGAL", "buy", 1, g["asks"][0]["price"])
        show("positions", await b.positions())
        g = await b.book("GGAL")
        await step(b, "2 venta GGAL al bid (misma rueda, T1)", "GGAL", "sell", 1, g["bids"][0]["price"])
        y = await b.book("YPFD")
        await step(b, "3 venta en corto YPFD", "YPFD", "sell", 1, y["bids"][0]["price"])
        d = await b.book("AL30D")
        await step(b, "4a compra 100 AL30D al ask", "AL30D", "buy", 100, d["asks"][0]["price"])
        a = await b.book("AL30")
        await step(b, "4b venta 100 AL30 (fungibilidad)", "AL30", "sell", 100, a["bids"][0]["price"])
        g = await b.book("GGAL")
        await step(b, "5 compra GGAL lejos del mercado (queda pendiente)", "GGAL", "buy", 1, round(g["bids"][0]["price"] * 0.95, 2))
        show("positions", await b.positions())
        show("cash", await b.cash())
        show("operations", await b.operations())


if __name__ == "__main__":
    anyio.run(main)
