from __future__ import annotations

import datetime as dt
import time

import anyio

from trading.env import STATE, load_env
from trading.sprint import say, warm

ARS_PICKS = ["NVDA", "AMZN", "YPFD", "GOOGL"]
USD_PICKS = ["NVDAD", "METAD"]
STOP_AT = dt.time(16, 59)


async def main() -> None:
    load_env()
    from mcpeers.iol.api import IOLApi, IOLApiError
    from trading.broker import Broker
    from trading.engine import FEE, Engine, retry, snapshot

    anchors, _ = warm(ARS_PICKS + USD_PICKS)
    async with IOLApi("real") as api:
        b = Broker(api)
        e = Engine(b, dt.datetime.combine(dt.date.today(), STOP_AT))
        for o in await retry(b.operations):
            if o.get("status") == "pending":
                try:
                    await retry(lambda oid=o["order_id"]: b.cancel(oid))
                except IOLApiError:
                    pass
        await anyio.sleep(2)
        st = await e.state(ARS_PICKS + USD_PICKS)
        for names, cur in ((ARS_PICKS, "ARS"), (USD_PICKS, "USD")):
            ranked = sorted((s for s in names if s in st.books and s in anchors),
                            key=lambda s: st.books[s].ask / anchors[s][0])
            sym = ranked[0]
            dev = (st.books[sym].ask / anchors[sym][0] - 1) * 1e4
            say(f"💥 todo a {sym}: ask {st.books[sym].ask} a {dev:.0f} bps del ancla")
            for _ in range(4):
                st = await e.state([sym])
                cash = st.ars if cur == "ARS" else st.usd
                bk = st.books[sym]
                if cash < bk.unit(bk.ask) * bk.lot * (1 + FEE) * 1.02:
                    break
                got = await e.buy_value(st, sym, cash * 0.985, f"todo invertido ({dev:.0f} bps)", slip_bps=10)
                if not got:
                    await anyio.sleep(2)
        say(f"todo invertido: {snapshot(await e.state(ARS_PICKS + USD_PICKS))}")
        while dt.datetime.now().time() < STOP_AT:
            await anyio.sleep(60)
            try:
                st = await e.state(ARS_PICKS + USD_PICKS)
                say(f"manteniendo: {snapshot(st)}")
            except IOLApiError:
                pass


if __name__ == "__main__":
    anyio.run(main)
