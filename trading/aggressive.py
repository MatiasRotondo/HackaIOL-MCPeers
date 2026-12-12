from __future__ import annotations

import datetime as dt
import json
import math
import os
import time

import anyio

from trading.dislocation import update
from trading.env import STATE, load_env

ARS_UNIVERSE = [
    "AL29", "AL30", "AL35", "AL41", "AE38", "GD29", "GD30", "GD35", "GD38", "GD41", "GD46", "BPOC7",
    "SPY", "QQQ", "IBIT", "AAPL", "NVDA", "MELI", "KO", "MSFT", "AMZN", "GOOGL", "EEM", "VIST",
    "META", "TSLA", "AMD", "PLTR", "BRKB", "DIA", "IWM", "JPM", "XLE", "XLF", "BABA", "XOM",
    "GGAL", "YPFD", "BMA", "PAMP",
]
USD_UNIVERSE: list[str] = []
ENTRY_BPS = 70
SNIPER_ENTRY_BPS = 45
SNIPER_DISCOUNT_BPS = 15
ARM_BPS = 40
DISARM_BPS = 25
MAX_ARMED = 3
MIN_PROFIT_BPS = 135
USD_MIN_PROFIT_BPS = 108
SNIPER_SELL_MIN_BPS = 112
SIZE = {"ARS": 2_500_000, "USD": 0}
MAX_POSITIONS = {"ARS": 4, "USD": 0}
MIN_ANCHOR_AGE_S = 10 * 60
BUY_SLIP_BPS = 5
CYCLE_S = float(os.environ.get("TRADING_CYCLE_S") or 0) or 8
NO_NEW_ENTRIES = dt.time(16, 45)
LATE_DIP_BPS = 95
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


async def warm_bars(
    api,
    universe: list[str],
    anchors: dict[str, tuple[float, float]],
    first_seen: dict[str, float],
) -> None:
    from mcpeers.iol.api import IOLApiError
    from trading.engine import retry

    now = time.time()
    cold = [s for s in universe if s not in anchors or now - first_seen.get(s, now) < MIN_ANCHOR_AGE_S]
    if not cold:
        return
    today = dt.date.today()
    sem = anyio.Semaphore(5)

    async def load(sym: str) -> None:
        async with sem:
            try:
                data = await retry(lambda: api.bars(sym, today, today))
            except (IOLApiError, Exception):
                return
        bars = data.get("bars", []) if isinstance(data, dict) else data
        if not bars:
            return
        bars = sorted(
            (b for b in bars if b.get("close") and b.get("timestamp")),
            key=lambda b: float(b["timestamp"]),
        )
        if not bars:
            return
        anchors.pop(sym, None)
        first_seen[sym] = float(bars[0]["timestamp"])
        for bar in bars:
            update(anchors, sym, float(bar["close"]), float(bar["timestamp"]))

    async with anyio.create_task_group() as tg:
        for sym in cold:
            tg.start_soon(load, sym)


def latest_buy_price(ops_list, sym: str) -> float | None:
    buys = [
        o for o in ops_list
        if o.get("symbol") == sym and o.get("type") == "Compra" and float((o.get("executed") or {}).get("qty") or 0) > 0
    ]
    if not buys:
        return None
    buys.sort(key=lambda o: str(o.get("execution_date") or o.get("order_date") or ""), reverse=True)
    return float(buys[0]["executed"]["price"])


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
    armed: dict[str, dict] = {}
    async with IOLApi("real") as api:
        b = Broker(api)
        e = Engine(b, dt.datetime.combine(dt.date.today(), STOP_AT))
        await warm_bars(api, universe, anchors, first_seen)
        now = time.time()
        hot = sum(1 for s in universe if s in anchors and now - first_seen.get(s, now) >= MIN_ANCHOR_AGE_S)
        ops = await retry(b.operations)
        ops_sorted = sorted(ops, key=lambda o: str(o.get("execution_date") or o.get("order_date") or ""), reverse=True)
        for o in ops_sorted:
            if o.get("status") == "pending":
                await safe_cancel(b, str(o["order_id"]))
            if o.get("type") == "Compra" and float((o.get("executed") or {}).get("qty") or 0) > 0:
                entries.setdefault(o["symbol"], float(o["executed"]["price"]))
        say(
            f"{'SIMULACIÓN (no opera) · ' if dry_run() else ''}"
            f"modo agresivo v2: {hot}/{len(universe)} activos calientes · entrada −{ENTRY_BPS} bps "
            f"(pasiva −{ARM_BPS}/−{ENTRY_BPS}, sniper −{SNIPER_ENTRY_BPS}) · salida ≥ +{MIN_PROFIT_BPS} bps · "
            f"tamaño {SIZE} · máx {MAX_POSITIONS}"
        )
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
            ops_list = await retry(b.operations)
            ops = {o["order_id"]: o for o in ops_list}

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

            for sym, o in list(armed.items()):
                op = ops.get(o["id"])
                if not op:
                    continue
                ex = op.get("executed") or {}
                ex_qty = float(ex.get("qty") or 0)
                if op["status"] == "completed" or (op["status"] in ("cancelled", "rejected") and ex_qty > 0):
                    ex_px = float(ex.get("price") or o["px"])
                    entries[sym] = ex_px
                    print(f"   ✓ compra {ex_qty:g} {sym} @ {ex_px} (pasiva armada)", flush=True)
                    armed.pop(sym)
                elif op["status"] in ("cancelled", "rejected"):
                    armed.pop(sym)

            held = {s: q for s, q in st.positions.items() if q > 0}

            for sym, o in list(armed.items()):
                bk = st.books.get(sym)
                if not bk or sym in held or at(FLATTEN_USD) or sym not in anchors:
                    await safe_cancel(b, o["id"])
                    armed.pop(sym, None)
                    continue
                dev = (bk.ask / anchors[sym][0] - 1) * 1e4
                disarm = -60 if at(NO_NEW_ENTRIES) else -DISARM_BPS
                lim_bps = LATE_DIP_BPS if at(NO_NEW_ENTRIES) else ENTRY_BPS
                desired_lim = math.floor(anchors[sym][0] * (1 - lim_bps / 1e4) * 100) / 100
                if dev > disarm or abs(o["px"] / desired_lim - 1) * 1e4 >= 15:
                    await safe_cancel(b, o["id"])
                    armed.pop(sym, None)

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
                if sym not in entries:
                    recovered = latest_buy_price(ops_list, sym)
                    if recovered:
                        entries[sym] = recovered
                ent = entries.get(sym, bk.mid)
                min_bps = USD_MIN_PROFIT_BPS if currency_of(sym) == "USD" else MIN_PROFIT_BPS
                bid_prem = (bk.bid / bk.bid2 - 1) * 1e4 if bk.bid2 > 0 else 0.0
                if bid_prem >= SNIPER_DISCOUNT_BPS and bk.bid >= ent * (1 + SNIPER_SELL_MIN_BPS / 1e4):
                    if sym in sells:
                        await safe_cancel(b, sells.pop(sym)["id"])
                    sold = await e.sell_qty(st, sym, qty, "sniper bid competidor", slip_bps=0)
                    if sold:
                        say(f"✅ venta {sold:g} {sym} @ {bk.bid} (entrada {ent}): "
                            f"{(bk.bid * 0.995 / (ent * 1.005) - 1) * 1e4:+.0f} bps netos")
                        entries.pop(sym, None)
                    continue
                target = math.ceil(max(anchors.get(sym, (bk.mid, 0))[0], ent * (1 + min_bps / 1e4)) * 100) / 100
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

            if not at(FLATTEN_USD):
                open_ars = sum(1 for s in held if currency_of(s) == "ARS")
                cash = st.ars
                eff_entry = LATE_DIP_BPS if at(NO_NEW_ENTRIES) else ENTRY_BPS
                sniper_thr = LATE_DIP_BPS if at(NO_NEW_ENTRIES) else SNIPER_ENTRY_BPS
                immediate = []
                for sym in ARS_UNIVERSE:
                    bk = st.books.get(sym)
                    if not bk or sym in held or sym not in anchors:
                        continue
                    if now - first_seen.get(sym, now) < MIN_ANCHOR_AGE_S:
                        continue
                    dev = (bk.ask / anchors[sym][0] - 1) * 1e4
                    ask_disc = (bk.ask2 / bk.ask - 1) * 1e4 if bk.ask2 > 0 else 0.0
                    is_sniper = (ask_disc >= SNIPER_DISCOUNT_BPS or bk.bid >= bk.ask) and dev <= -sniper_thr
                    is_dip = dev <= -eff_entry
                    if is_sniper or is_dip:
                        score = dev + bk.spread_bps - ask_disc
                        immediate.append((score, dev, ask_disc, is_sniper, sym))

                for _, dev, ask_disc, is_sniper, sym in sorted(immediate):
                    if open_ars >= MAX_POSITIONS["ARS"]:
                        break
                    if sym in armed:
                        old = armed.pop(sym)
                        await safe_cancel(b, old["id"])
                        cash += old["val"]
                    if cash < SIZE["ARS"] * 0.98 and armed:
                        for asym, ao in sorted(armed.items(), key=lambda kv: -kv[1]["score"]):
                            await safe_cancel(b, ao["id"])
                            armed.pop(asym)
                            cash += ao["val"]
                            if cash >= SIZE["ARS"]:
                                break
                    value = min(SIZE["ARS"], cash * 0.98)
                    if value < SIZE["ARS"] * 0.2:
                        break
                    bk = st.books[sym]
                    tag = f"sniper -{ask_disc:.0f}bps" if is_sniper else f"señal {dev:.0f} bps"
                    say(f"💥 señal {sym}: ask {bk.ask} a {dev:.0f} bps del ancla {anchors[sym][0]:.2f} ({tag})")
                    slip = 0 if is_sniper else BUY_SLIP_BPS
                    got, fill_px = await e.buy_fill(st, sym, value, tag, slip_bps=slip)
                    if got > 0:
                        entries[sym] = fill_px
                        held[sym] = got
                        open_ars += 1
                        cash -= got * bk.unit(fill_px) * 1.005

                if open_ars + len(armed) < MAX_POSITIONS["ARS"] and len(armed) < MAX_ARMED and cash >= SIZE["ARS"] * 0.4:
                    arm_thr = 65 if at(NO_NEW_ENTRIES) else ARM_BPS
                    lim_bps = LATE_DIP_BPS if at(NO_NEW_ENTRIES) else ENTRY_BPS
                    candidates = []
                    for sym in ARS_UNIVERSE:
                        bk = st.books.get(sym)
                        if not bk or sym in held or sym in armed or sym not in anchors:
                            continue
                        if now - first_seen.get(sym, now) < MIN_ANCHOR_AGE_S:
                            continue
                        dev = (bk.ask / anchors[sym][0] - 1) * 1e4
                        if dev <= -arm_thr:
                            candidates.append((dev + bk.spread_bps, sym))
                    for score, sym in sorted(candidates):
                        if open_ars + len(armed) >= MAX_POSITIONS["ARS"] or len(armed) >= MAX_ARMED:
                            break
                        value = min(SIZE["ARS"], cash * 0.96)
                        if value < SIZE["ARS"] * 0.4:
                            break
                        bk = st.books[sym]
                        limit = math.floor(anchors[sym][0] * (1 - lim_bps / 1e4) * 100) / 100
                        qty = int(value / (bk.unit(limit) * 1.005) / bk.lot) * bk.lot
                        if qty <= 0:
                            continue
                        try:
                            r = await retry(lambda: b.order(sym, "buy", qty, limit, reason=f"pasiva armada -{lim_bps} bps"))
                            cost = qty * bk.unit(limit) * 1.005
                            armed[sym] = {"id": str(r["order_id"]), "px": limit, "qty": qty, "val": cost, "score": score}
                            cash -= cost
                        except IOLApiError as exc:
                            say(f"✗ pasiva {qty} {sym} @ {limit}: {exc.message}")

            if cycle % 50 == 1:
                say(f"ciclo {cycle}: {snapshot(st)} · ventas {len(sells)} · pasivas {len(armed)}")
            await anyio.sleep(max(0.5, CYCLE_S - (time.time() - t0)))

        for o in list(sells.values()) + list(armed.values()):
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
