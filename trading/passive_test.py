from __future__ import annotations

import time

import anyio

from trading.env import load_env

SYMBOLS = ("MELI", "SPY", "NVDA", "AL30", "GD35", "KO")


async def main() -> None:
    load_env()
    from mcpeers.iol.api import IOLApi
    from trading.broker import Broker

    async with IOLApi("real") as api:
        b = Broker(api)
        orders = {}
        for sym in SYMBOLS:
            d = await b.book(sym)
            qty = 100 if sym in ("AL30", "GD35") else 1
            r = await b.order(sym, "buy", qty, d["bids"][0]["price"], reason="experimento: pasiva al bid, 4 min")
            orders[r["order_id"]] = {"sym": sym, "limit": d["bids"][0]["price"], "min_ask": 1e18, "crossed_at": None,
                                     "filled_at": None, "qty": qty}
        t0 = time.time()
        while time.time() - t0 < 240:
            for oid, o in orders.items():
                if o["filled_at"]:
                    continue
                d = await b.book(o["sym"])
                ask = d["asks"][0]["price"]
                o["min_ask"] = min(o["min_ask"], ask)
                if ask <= o["limit"] and o["crossed_at"] is None:
                    o["crossed_at"] = round(time.time() - t0)
            ops = {x["order_id"]: x for x in await b.operations()}
            for oid, o in orders.items():
                if not o["filled_at"] and ops.get(oid, {}).get("status") == "completed":
                    o["filled_at"] = round(time.time() - t0)
                    o["exec"] = ops[oid]["executed"]
            if all(o["filled_at"] for o in orders.values()):
                break
            await anyio.sleep(4)
        for oid, o in orders.items():
            if not o["filled_at"]:
                await b.cancel(oid)
            print(o["sym"], "limit", o["limit"], "min_ask", o["min_ask"], "cruzó", o["crossed_at"], "ejecutada",
                  o["filled_at"], o.get("exec"))
        print("positions", await b.positions(), "cash", await b.cash())


if __name__ == "__main__":
    anyio.run(main)
