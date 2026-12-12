from __future__ import annotations

import json
import sys
import time

import anyio

from trading.env import STATE, load_env

UNIVERSE = [
    "SPY", "QQQ", "IBIT", "AAPL", "NVDA", "MELI", "KO", "MSFT", "AMZN", "GOOGL", "EEM", "VIST",
    "AL30", "GD30", "AL35", "GD35", "AL41", "AE38", "GGAL", "YPFD",
    "SPYD", "IBITD", "NVDAD", "AL30D", "GD30D",
]

PERIOD = 6.0


async def main(seconds: float) -> None:
    load_env()
    from mcpeers.iol.api import IOLApi, IOLApiError

    out = (STATE / "ticks.jsonl").open("a", encoding="utf-8")
    deadline = time.time() + seconds
    limiter = anyio.Semaphore(2)
    async with IOLApi("real") as api:
        async def one(symbol: str) -> None:
            async with limiter:
                try:
                    d = await api.depth(symbol)
                except (IOLApiError, Exception) as exc:
                    out.write(json.dumps({"ts": time.time(), "s": symbol, "err": str(exc)[:120]}) + "\n")
                    return
            bid = d["bids"][0] if d.get("bids") else {}
            ask = d["asks"][0] if d.get("asks") else {}
            out.write(json.dumps({"ts": time.time(), "s": symbol, "b": bid.get("price"), "bs": bid.get("size"),
                                  "a": ask.get("price"), "as": ask.get("size"), "u": d.get("last_updated"),
                                  "lot": d.get("lot_size")}) + "\n")

        while time.time() < deadline:
            start = time.time()
            async with anyio.create_task_group() as tg:
                for s in UNIVERSE:
                    tg.start_soon(one, s)
            out.flush()
            await anyio.sleep(max(0.0, PERIOD - (time.time() - start)))
    out.close()


if __name__ == "__main__":
    anyio.run(main, float(sys.argv[1]) if len(sys.argv) > 1 else 3 * 3600)
