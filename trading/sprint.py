from __future__ import annotations

import datetime as dt
import json
import math
import os
import time

import anyio

from trading.dislocation import update
from trading.env import STATE, load_env

ARS_UNIVERSE = ["NVDA", "AMZN", "YPFD", "GOOGL", "GGAL", "MELI", "MSFT", "EEM", "QQQ", "IBIT", "AL30", "AL35",
                "AE38", "KO", "SPY", "AMD"]
USD_UNIVERSE = ["NVDAD", "METAD", "AAPLD", "SPYD"]
ENTRY_BPS = 50
TARGET_BPS = 120
REQUOTE_BPS = 12
SLOTS = {"ARS": 8, "USD": 5}
MIN_ANCHOR_AGE_S = 10 * 60
CYCLE_S = float(os.environ.get("TRADING_CYCLE_S") or 0) or 7
FINAL_ALL_IN = os.environ.get("SPRINT_FINAL_ALL_IN", "1") == "1"
FINAL_PICKS = 3
FINAL_AT = dt.time(16, 50)
STOP_AT = dt.time(16, 58)


def at(t: dt.time) -> bool:
    return dt.datetime.now().time() >= t


def say(msg: str) -> None:
    line = f"{dt.datetime.now():%H:%M:%S} {msg}"
    print(line, flush=True)
    with (STATE / "sprint.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def warm(universe: list[str]) -> tuple[dict[str, tuple[float, float]], dict[str, float]]:
    anchors: dict[str, tuple[float, float]] = {}
    first: dict[str, float] = {}
    path = STATE / "ticks.jsonl"
    if path.exists():
        for line in path.open(encoding="utf-8"):
            r = json.loads(line)
            if r.get("b") and r.get("a") and r["s"] in universe:
                first.setdefault(r["s"], r["ts"])
                update(anchors, r["s"], (r["b"] + r["a"]) / 2, r["ts"])
    return anchors, first


def cents_down(x: float) -> float:
    return math.floor(x * 100) / 100


def cents_up(x: float) -> float:
    return math.ceil(x * 100) / 100


async def main() -> None:
    load_env()
    from mcpeers.iol.api import IOLApiError
    from mcpeers.iol.api import IOLApi
    from trading.broker import Broker
    from trading.engine import FEE, Engine, currency_of, retry, snapshot

    universe = ARS_UNIVERSE + USD_UNIVERSE
    anchors, first_seen = warm(universe)
    ticks = (STATE / "ticks.jsonl").open("a", encoding="utf-8")
    entries: dict[str, float] = {}
    buys: dict[str, dict] = {}
    sells: dict[str, dict] = {}
    final_done = False

    async with IOLApi("real") as api:
        b = Broker(api)
        e = Engine(b, dt.datetime.combine(dt.date.today(), STOP_AT))

        async def cancel(oid: str) -> None:
            try:
                await retry(lambda: b.cancel(oid))
            except IOLApiError:
                pass

        ops = await retry(b.operations)
        for o in ops:
            if o.get("status") == "pending":
                await cancel(o["order_id"])
            if o.get("type") == "Compra" and float((o.get("executed") or {}).get("qty") or 0) > 0:
                entries.setdefault(o["symbol"], float(o["executed"]["price"]))
        say(f"sprint: entrada pasiva −{ENTRY_BPS} bps · salida +{TARGET_BPS} bps · slots {SLOTS} · "
            f"todo invertido a las {FINAL_AT:%H:%M}: {'sí' if FINAL_ALL_IN else 'no'}")

        while not at(STOP_AT):
            t0 = time.time()
            held_now = await retry(b.positions)
            st = await e.state(sorted(set(universe) | set(held_now)))
            now = time.time()
            for sym, bk in st.books.items():
                ticks.write(json.dumps({"ts": now, "s": sym, "b": bk.bid, "bs": bk.bid_size, "a": bk.ask,
                                        "as": bk.ask_size, "lot": bk.lot}) + "\n")
                first_seen.setdefault(sym, now)
                update(anchors, sym, bk.mid, now)
            ticks.flush()

            ops = {o["order_id"]: o for o in await retry(b.operations)}
            for sym, o in list(buys.items()):
                op = ops.get(o["id"])
                if not op:
                    continue
                qty = float((op.get("executed") or {}).get("qty") or 0)
                if op["status"] == "completed" or (op["status"] == "cancelled" and qty > 0):
                    entries[sym] = float(op["executed"]["price"])
                    print(f"   ✓ compra {qty:g} {sym} @ {entries[sym]} (pasiva)", flush=True)
                    buys.pop(sym)
                elif op["status"] in ("cancelled", "rejected"):
                    buys.pop(sym)
            for sym, o in list(sells.items()):
                op = ops.get(o["id"])
                if op and op["status"] == "completed":
                    px = float(op["executed"]["price"])
                    ent = entries.get(sym, px)
                    say(f"✅ venta {op['executed']['qty']} {sym} @ {px} (entrada {ent}): "
                        f"{(px * (1 - FEE) / (ent * (1 + FEE)) - 1) * 1e4:+.0f} bps netos")
                    sells.pop(sym)
                    entries.pop(sym, None)
                elif op and op["status"] in ("cancelled", "rejected"):
                    sells.pop(sym)

            held = {s: q for s, q in st.positions.items() if q > 0}
            for sym, qty in held.items():
                bk = st.books.get(sym)
                if not bk or sym in buys:
                    continue
                ent = entries.get(sym, bk.mid)
                target = cents_up(max(ent * (1 + TARGET_BPS / 1e4), bk.ask))
                cur = sells.get(sym)
                if cur and cur["qty"] >= qty:
                    continue
                if cur:
                    await cancel(cur["id"])
                    sells.pop(sym)
                try:
                    r = await retry(lambda: b.order(sym, "sell", qty, target, reason=f"salida sprint (entrada {ent})"))
                    sells[sym] = {"id": str(r["order_id"]), "px": target, "qty": qty}
                except IOLApiError as exc:
                    say(f"✗ venta {qty} {sym} @ {target}: {exc.message}")

            if at(FINAL_AT):
                if not final_done:
                    for sym, o in list(buys.items()):
                        await cancel(o["id"])
                        buys.pop(sym)
                    if FINAL_ALL_IN:
                        st = await e.state(sorted(set(universe) | set(held)))
                        for cur_name, names in (("ARS", ARS_UNIVERSE), ("USD", USD_UNIVERSE)):
                            cash = st.ars if cur_name == "ARS" else st.usd
                            ranked = sorted((s for s in names if s in st.books and s in anchors),
                                            key=lambda s: st.books[s].ask / anchors[s][0])
                            picks = ranked[:FINAL_PICKS]
                            for sym in picks:
                                value = cash * 0.98 / max(1, len(picks) - picks.index(sym))
                                got = await e.buy_value(st, sym, value, "todo invertido al cierre", slip_bps=10)
                                if got:
                                    cash -= got * st.books[sym].unit(st.books[sym].ask) * (1 + FEE)
                                    entries[sym] = st.books[sym].ask
                        say(f"todo invertido al cierre: {snapshot(await e.state(sorted(set(universe))))}")
                    final_done = True
            else:
                for cur_name, names in (("ARS", ARS_UNIVERSE), ("USD", USD_UNIVERSE)):
                    equity = st.value_in(cur_name)
                    slot = equity / SLOTS[cur_name]
                    used = sum(1 for s in held if currency_of(s) == cur_name) + \
                        sum(1 for s in buys if currency_of(s) == cur_name)
                    cash = st.ars if cur_name == "ARS" else st.usd
                    for sym in names:
                        o = buys.get(sym)
                        bk = st.books.get(sym)
                        if not o or not bk or sym not in anchors:
                            continue
                        want = cents_down(min(anchors[sym][0] * (1 - ENTRY_BPS / 1e4), bk.ask))
                        if abs(want / o["px"] - 1) * 1e4 > REQUOTE_BPS:
                            await cancel(o["id"])
                            buys.pop(sym)
                            used -= 1
                            cash += o["reserved"]
                    candidates = []
                    for sym in names:
                        bk = st.books.get(sym)
                        if not bk or sym in held or sym in buys or sym not in anchors:
                            continue
                        if now - first_seen.get(sym, now) < MIN_ANCHOR_AGE_S:
                            continue
                        candidates.append((bk.ask / anchors[sym][0], sym))
                    for _, sym in sorted(candidates):
                        if used >= SLOTS[cur_name]:
                            break
                        bk = st.books[sym]
                        price = cents_down(min(anchors[sym][0] * (1 - ENTRY_BPS / 1e4), bk.ask))
                        value = min(slot, cash * 0.98)
                        qty = int(value / (bk.unit(price) * (1 + FEE)) / bk.lot) * bk.lot
                        if qty <= 0:
                            break
                        try:
                            r = await retry(lambda: b.order(sym, "buy", qty, price, reason=f"entrada pasiva −{ENTRY_BPS}"))
                        except IOLApiError as exc:
                            say(f"✗ compra {qty} {sym} @ {price}: {exc.message}")
                            continue
                        reserved = qty * bk.unit(price) * (1 + FEE)
                        buys[sym] = {"id": str(r["order_id"]), "px": price, "qty": qty, "reserved": reserved}
                        cash -= reserved
                        used += 1
            await anyio.sleep(max(0.5, CYCLE_S - (time.time() - t0)))

        for sym, o in list(buys.items()):
            await cancel(o["id"])
        say(f"fin sprint: {snapshot(await e.state(sorted(set(universe))))}")


async def supervise() -> None:
    from mcpeers.iol.api import IOLApiError
    while not at(STOP_AT):
        try:
            await main()
            return
        except (IOLApiError, OSError) as exc:
            say(f"✗ reinicio tras error: {exc}")
            await anyio.sleep(10)


if __name__ == "__main__":
    anyio.run(supervise)
