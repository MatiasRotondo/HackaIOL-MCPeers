from __future__ import annotations

import datetime as dt
import json
import math
import sys
import time

import anyio

from trading.env import STATE, load_env

UNIVERSE = ["SPY", "QQQ", "IBIT", "AAPL", "NVDA", "MELI", "KO", "MSFT", "AMZN", "GOOGL", "EEM", "VIST",
            "AL30", "GD30", "AL35", "GD35", "AL41", "AE38", "GGAL", "YPFD"]
HALF_LIFE_S = 15 * 60
ENTRY_BPS = 70
REQUOTE_BPS = 20
MIN_PROFIT_BPS = 115
SIZE_ARS = 500_000
CYCLE_S = 15
STOP_AT = dt.time(16, 58)


def warm_anchors() -> dict[str, tuple[float, float]]:
    anchors: dict[str, tuple[float, float]] = {}
    path = STATE / "ticks.jsonl"
    if not path.exists():
        return anchors
    for line in path.open(encoding="utf-8"):
        r = json.loads(line)
        if r.get("b") and r.get("a") and r["s"] in UNIVERSE:
            update(anchors, r["s"], (r["b"] + r["a"]) / 2, r["ts"])
    return anchors


def update(anchors: dict[str, tuple[float, float]], sym: str, mid: float, ts: float) -> float:
    if sym not in anchors:
        anchors[sym] = (mid, ts)
        return mid
    value, last = anchors[sym]
    w = 1 - math.exp(-math.log(2) * max(0.0, ts - last) / HALF_LIFE_S)
    value += w * (mid - value)
    anchors[sym] = (value, ts)
    return value


def say(msg: str) -> None:
    line = f"{dt.datetime.now():%H:%M:%S} {msg}"
    print(line, flush=True)
    with (STATE / "dislocation.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


async def main(dry: bool) -> None:
    load_env()
    from mcpeers.iol.api import IOLApi, IOLApiError
    from trading.broker import Broker
    from trading.engine import Engine, retry, snapshot

    anchors = warm_anchors()
    say(f"anclas precargadas: {len(anchors)} · entrada −{ENTRY_BPS} bps · salida ≥ +{MIN_PROFIT_BPS} bps · "
        f"{'DRY' if dry else 'OPERANDO'}")
    buys: dict[str, dict] = {}
    sells: dict[str, dict] = {}
    entries: dict[str, float] = {}
    end = dt.datetime.combine(dt.date.today(), STOP_AT)
    async with IOLApi("real") as api:
        b = Broker(api)
        e = Engine(b, end)
        ops = await retry(b.operations)
        stale = [o["order_id"] for o in ops if o.get("status") == "pending"]
        for oid in stale:
            await cancel(b, oid, dry)
        say(f"órdenes pendientes canceladas al arrancar: {len(stale)}")
        for o in ops:
            if o.get("type") == "Compra" and o.get("status") == "completed":
                entries.setdefault(o["symbol"], float(o["executed"]["price"]))
        cycle = 0
        while dt.datetime.now() < end:
            cycle += 1
            t0 = time.time()
            say(f"ciclo {cycle}: leyendo estado") if cycle <= 2 else None
            st = await e.state(UNIVERSE)
            for sym, bk in st.books.items():
                if sym in UNIVERSE:
                    update(anchors, sym, bk.mid, time.time())
            ops = {o["order_id"]: o for o in await retry(b.operations)}
            for sym, o in list(buys.items()):
                op = ops.get(o["id"])
                if op and op["status"] == "completed":
                    entries[sym] = float(op["executed"]["price"])
                    say(f"💥 compra ejecutada {op['executed']['qty']} {sym} @ {entries[sym]} (ancla {anchors[sym][0]:.2f})")
                    buys.pop(sym)
                elif op and op["status"] in ("cancelled", "rejected"):
                    buys.pop(sym)
            for sym, o in list(sells.items()):
                op = ops.get(o["id"])
                if op and op["status"] == "completed":
                    px = float(op["executed"]["price"])
                    say(f"✅ venta ejecutada {op['executed']['qty']} {sym} @ {px} (entrada {entries.get(sym)}): "
                        f"{(px * 0.995 / (entries.get(sym, px) * 1.005) - 1) * 1e4:+.0f} bps netos")
                    sells.pop(sym)
                    entries.pop(sym, None)
                elif op and op["status"] in ("cancelled", "rejected"):
                    sells.pop(sym)
            for sym in UNIVERSE:
                bk = st.books.get(sym)
                if not bk or sym not in anchors:
                    continue
                anchor = anchors[sym][0]
                held = st.positions.get(sym, 0)
                if held > 0:
                    if sym in buys:
                        await cancel(b, buys.pop(sym)["id"], dry)
                    entry = entries.get(sym, bk.mid)
                    target = max(anchor, entry * (1 + MIN_PROFIT_BPS / 1e4))
                    target = math.ceil(target * 100) / 100
                    cur = sells.get(sym)
                    if cur and abs(cur["px"] / target - 1) * 1e4 < REQUOTE_BPS and cur["qty"] == held:
                        continue
                    if cur:
                        await cancel(b, cur["id"], dry)
                        sells.pop(sym)
                    oid = await place(b, sym, "sell", held, target, f"salida dislocación (entrada {entry})", dry)
                    if oid:
                        sells[sym] = {"id": oid, "px": target, "qty": held}
                    continue
                limit = math.floor(anchor * (1 - ENTRY_BPS / 1e4) * 100) / 100
                cur = buys.get(sym)
                if cur and abs(cur["px"] / limit - 1) * 1e4 < REQUOTE_BPS:
                    continue
                if cur:
                    await cancel(b, cur["id"], dry)
                    buys.pop(sym)
                qty = int(SIZE_ARS / (bk.unit(limit) * 1.005) / bk.lot) * bk.lot
                if qty <= 0:
                    continue
                oid = await place(b, sym, "buy", qty, limit, f"entrada dislocación −{ENTRY_BPS} bps", dry)
                if oid:
                    buys[sym] = {"id": oid, "px": limit}
            if cycle % 20 == 1:
                say(f"ciclo {cycle}: {snapshot(st)} · compras en espera {len(buys)} · ventas en espera {len(sells)}")
            await anyio.sleep(max(1.0, CYCLE_S - (time.time() - t0)))
        for o in list(buys.values()) + list(sells.values()):
            await cancel(b, o["id"], dry)
        st = await e.state(UNIVERSE)
        say(f"fin {STOP_AT}: órdenes canceladas · {snapshot(st)}")


async def place(b, sym: str, side: str, qty: float, px: float, reason: str, dry: bool) -> str | None:
    from mcpeers.iol.api import IOLApiError
    from trading.engine import retry
    if dry:
        say(f"[dry] {side} {qty} {sym} @ {px}")
        return f"dry-{sym}-{side}-{px}"
    try:
        r = await retry(lambda: b.order(sym, side, qty, px, reason=reason))
        return str(r.get("order_id"))
    except IOLApiError as exc:
        say(f"✗ {side} {qty} {sym} @ {px}: {exc.message}")
        return None


async def cancel(b, oid: str, dry: bool) -> None:
    from mcpeers.iol.api import IOLApiError
    from trading.engine import retry
    if dry or oid.startswith("dry-"):
        return
    try:
        await retry(lambda: b.cancel(oid))
    except IOLApiError:
        pass


if __name__ == "__main__":
    anyio.run(main, "--dry" in sys.argv)
