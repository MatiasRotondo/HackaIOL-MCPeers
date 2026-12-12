from __future__ import annotations

import datetime as dt
import json
import math
import os
import time

import anyio

from trading.dislocation import update
from trading.env import STATE, load_env

ARS_UNIVERSE = ["SPY", "QQQ", "IBIT", "AAPL", "NVDA", "MELI", "KO", "MSFT", "AMZN", "GOOGL", "EEM", "VIST",
                "AL30", "GD30", "AL35", "GD35", "AL41", "AE38", "GGAL", "YPFD"]
USD_UNIVERSE = ["SPYD", "NVDAD", "AAPLD", "METAD"]
ENTRY_BPS = 60
MIN_PROFIT_BPS = 115
SIZE = {"ARS": 1_000_000, "USD": 800}
MAX_POSITIONS = {"ARS": 10, "USD": 6}
MIN_ANCHOR_AGE_S = 10 * 60
BUY_SLIP_BPS = 5
CYCLE_S = float(os.environ.get("TRADING_CYCLE_S") or 0) or 6
NO_NEW_ENTRIES = dt.time(16, 45)
FLATTEN_USD = dt.time(16, 56)
STOP_AT = dt.time(16, 58)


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


def say(msg: str) -> None:
    line = f"{dt.datetime.now():%H:%M:%S} {msg}"
    print(line, flush=True)
    with (STATE / "aggressive.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def at(t: dt.time) -> bool:
    return dt.datetime.now().time() >= t


async def main() -> None:
    load_env()
    from mcpeers.iol.api import IOLApi, IOLApiError
    from trading.broker import Broker, dry_run
    from trading.engine import Engine, currency_of, retry, snapshot

    universe = ARS_UNIVERSE + USD_UNIVERSE
    anchors, first_seen = warm(universe)
    ticks = (STATE / "ticks.jsonl").open("a", encoding="utf-8")
    entries: dict[str, float] = {}
    sells: dict[str, dict] = {}
    async with IOLApi("real") as api:
        b = Broker(api)
        e = Engine(b, dt.datetime.combine(dt.date.today(), STOP_AT))
        ops = await retry(b.operations)
        for o in ops:
            if o.get("status") == "pending":
                try:
                    await retry(lambda oid=o["order_id"]: b.cancel(oid))
                except IOLApiError:
                    pass
            if o.get("type") == "Compra" and float((o.get("executed") or {}).get("qty") or 0) > 0:
                entries.setdefault(o["symbol"], float(o["executed"]["price"]))
        say(f"{'SIMULACIÓN (no opera) · ' if dry_run() else ''}modo agresivo: entrada −{ENTRY_BPS} bps · salida ≥ +{MIN_PROFIT_BPS} bps · tamaño {SIZE} · máx {MAX_POSITIONS}")
        cycle = 0
        while not at(STOP_AT):
            cycle += 1
            t0 = time.time()
            st = await e.state(universe)
            now = time.time()
            for sym, bk in st.books.items():
                ticks.write(json.dumps({"ts": now, "s": sym, "b": bk.bid, "bs": bk.bid_size, "a": bk.ask,
                                        "as": bk.ask_size, "lot": bk.lot}) + "\n")
                first_seen.setdefault(sym, now)
                update(anchors, sym, bk.mid, now)
            ticks.flush()
            ops = {o["order_id"]: o for o in await retry(b.operations)}
            for sym, o in list(sells.items()):
                op = ops.get(o["id"])
                if op and op["status"] == "completed":
                    px = float(op["executed"]["price"])
                    ent = entries.get(sym, px)
                    say(f"✅ venta {op['executed']['qty']} {sym} @ {px} (entrada {ent}): "
                        f"{(px * 0.995 / (ent * 1.005) - 1) * 1e4:+.0f} bps netos")
                    sells.pop(sym)
                    entries.pop(sym, None)
                elif op and op["status"] in ("cancelled", "rejected"):
                    sells.pop(sym)
            held = {s: q for s, q in st.positions.items() if q > 0}
            if at(FLATTEN_USD):
                for sym, qty in held.items():
                    if currency_of(sym) == "USD":
                        if sym in sells:
                            await safe_cancel(b, sells.pop(sym)["id"])
                        await e.sell_qty(st, sym, qty, "cierre USD antes de las 17", slip_bps=10)
            for sym, qty in held.items():
                bk = st.books.get(sym)
                if not bk or (at(FLATTEN_USD) and currency_of(sym) == "USD"):
                    continue
                ent = entries.get(sym, bk.mid)
                target = math.ceil(max(anchors.get(sym, (bk.mid, 0))[0], ent * (1 + MIN_PROFIT_BPS / 1e4)) * 100) / 100
                cur = sells.get(sym)
                if cur and abs(cur["px"] / target - 1) * 1e4 < 15 and cur["qty"] >= qty:
                    continue
                if cur:
                    await safe_cancel(b, cur["id"])
                    sells.pop(sym)
                try:
                    r = await retry(lambda: b.order(sym, "sell", qty, target, reason=f"salida (entrada {ent})"))
                    sells[sym] = {"id": str(r["order_id"]), "px": target, "qty": qty}
                except IOLApiError as exc:
                    say(f"✗ venta {qty} {sym} @ {target}: {exc.message}")
            if not at(NO_NEW_ENTRIES):
                for cur_name in ("ARS", "USD"):
                    names = ARS_UNIVERSE if cur_name == "ARS" else USD_UNIVERSE
                    open_n = sum(1 for s in held if currency_of(s) == cur_name)
                    cash = st.ars if cur_name == "ARS" else st.usd
                    signals = []
                    for sym in names:
                        bk = st.books.get(sym)
                        if not bk or sym in held or sym not in anchors:
                            continue
                        if now - first_seen.get(sym, now) < MIN_ANCHOR_AGE_S:
                            continue
                        dev = (bk.ask / anchors[sym][0] - 1) * 1e4
                        if dev <= -ENTRY_BPS:
                            signals.append((dev, sym))
                    for dev, sym in sorted(signals):
                        if open_n >= MAX_POSITIONS[cur_name]:
                            break
                        value = min(SIZE[cur_name], cash * 0.98)
                        if value < SIZE[cur_name] * 0.2:
                            break
                        bk = st.books[sym]
                        say(f"💥 señal {sym}: ask {bk.ask} a {dev:.0f} bps del ancla {anchors[sym][0]:.2f}")
                        got = await e.buy_value(st, sym, value, f"señal {dev:.0f} bps", slip_bps=BUY_SLIP_BPS)
                        if got:
                            entries[sym] = bk.ask
                            open_n += 1
                            cash -= got * bk.unit(bk.ask) * 1.005
            if cycle % 50 == 1:
                say(f"ciclo {cycle}: {snapshot(st)} · ventas en espera {len(sells)}")
            await anyio.sleep(max(0.5, CYCLE_S - (time.time() - t0)))
        for o in list(sells.values()):
            await safe_cancel(b, o["id"])
        st = await e.state(universe)
        say(f"fin: {snapshot(st)}")


async def safe_cancel(b, oid: str) -> None:
    from mcpeers.iol.api import IOLApiError
    from trading.engine import retry
    try:
        await retry(lambda: b.cancel(oid))
    except IOLApiError:
        pass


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
