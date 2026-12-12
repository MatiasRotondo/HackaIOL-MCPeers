from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from pathlib import Path

import shutil

import anyio
from bisect import bisect_right

from trading.env import STATE, load_env

DB = STATE / "trading_work.db"
PUBLISH_DIR = STATE / "dash"
PUBLISHED = PUBLISH_DIR / "trading.db"
HALF_LIFE_S = 15 * 60
ENTRY_BPS = 60
TARGET_BPS = 115
FEE = 0.005
START = {"ARS": 10_000_000.0, "USD": 10_000.0}

SCHEMA = """
PRAGMA journal_mode=DELETE;
CREATE TABLE IF NOT EXISTS ticks (ts REAL, symbol TEXT, bid REAL, ask REAL, mid REAL, anchor REAL, dev_bps REAL, lot INTEGER);
CREATE INDEX IF NOT EXISTS ticks_sym_ts ON ticks(symbol, ts);
CREATE TABLE IF NOT EXISTS latest (symbol TEXT PRIMARY KEY, ts REAL, bid REAL, ask REAL, mid REAL, anchor REAL,
    dev_bps REAL, lot INTEGER, currency TEXT);
CREATE TABLE IF NOT EXISTS trades (order_id TEXT PRIMARY KEY, ts REAL, symbol TEXT, side TEXT, qty REAL, price REAL,
    amount REAL, currency TEXT, status TEXT, net_bps REAL);
CREATE TABLE IF NOT EXISTS equity (ts REAL PRIMARY KEY, value_ars REAL, value_usd REAL, pnl_ars REAL, pnl_usd REAL,
    pnl_ars_bps REAL, pnl_usd_bps REAL);
CREATE TABLE IF NOT EXISTS positions (symbol TEXT PRIMARY KEY, currency TEXT, qty REAL, entry REAL, bid REAL,
    value REAL, pnl REAL, pnl_bps REAL, target REAL, to_target_bps REAL);
CREATE TABLE IF NOT EXISTS pnl (currency TEXT PRIMARY KEY, realized REAL, unrealized REAL, total REAL);
CREATE TABLE IF NOT EXISTS realized_hist (ts REAL, ars REAL, usd REAL);
CREATE TABLE IF NOT EXISTS events (ts REAL, msg TEXT);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def publish(db: sqlite3.Connection) -> None:
    PUBLISH_DIR.mkdir(parents=True, exist_ok=True)
    tmp = PUBLISH_DIR / "trading.db.tmp"
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    db.backup(out)
    out.execute("PRAGMA journal_mode=DELETE")
    out.close()
    tmp.replace(PUBLISHED)


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(DB, isolation_level=None)
    db.executescript(SCHEMA)
    return db


class Tail:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.offset = 0

    def lines(self) -> list[str]:
        if not self.path.exists():
            return []
        if self.path.stat().st_size < self.offset:
            self.offset = 0
        with self.path.open("rb") as f:
            f.seek(self.offset)
            data = f.read()
        cut = data.rfind(b"\n")
        if cut < 0:
            return []
        self.offset += cut + 1
        return data[: cut + 1].decode("utf-8", "replace").splitlines()


def currency_of(symbol: str) -> str:
    from trading.engine import currency_of as cur
    return cur(symbol)


def ingest_ticks(db: sqlite3.Connection, tail: Tail, anchors: dict[str, tuple[float, float]]) -> None:
    rows, latest = [], {}
    for line in tail.lines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if not r.get("b") or not r.get("a"):
            continue
        sym, ts, mid = r["s"], float(r["ts"]), (r["b"] + r["a"]) / 2
        if sym in anchors:
            value, last = anchors[sym]
            w = 1 - math.exp(-math.log(2) * max(0.0, ts - last) / HALF_LIFE_S)
            value += w * (mid - value)
        else:
            value = mid
        anchors[sym] = (value, ts)
        dev = (r["a"] / value - 1) * 1e4
        lot = int(r.get("lot") or 1)
        rows.append((ts, sym, r["b"], r["a"], mid, value, dev, lot))
        latest[sym] = (sym, ts, r["b"], r["a"], mid, value, dev, lot, currency_of(sym))
    if rows:
        db.executemany("INSERT INTO ticks VALUES (?,?,?,?,?,?,?,?)", rows)
        db.executemany("INSERT OR REPLACE INTO latest VALUES (?,?,?,?,?,?,?,?,?)", latest.values())


def fmt(value: float, decimals: int = 2) -> str:
    text = f"{value:,.{decimals}f}"
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def friendly(msg: str) -> str | None:
    m = re.match(r"💥 señal (\S+): ask ([\d.]+) a (-?\d+) bps", msg)
    if m:
        return f"🔎 {m[1]} cayó {fmt(abs(int(m[3])) / 100)} % debajo de su precio habitual: oportunidad de compra"
    m = re.match(r"✓ compra ([\d.]+) (\S+) @ ([\d.]+)", msg)
    if m:
        return f"🛒 Compró {fmt(float(m[1]), 0)} {m[2]} a {fmt(float(m[3]))} y dejó la venta puesta 1,15 % más arriba"
    m = re.match(r"◌ compra simulada ([\d.]+) (\S+) @ ([\d.]+)", msg)
    if m:
        return f"🧪 Simulación: compraría {fmt(float(m[1]), 0)} {m[2]} a {fmt(float(m[3]))} (no se mandó la orden)"
    m = re.match(r"✗ compra [\d.]+ (\S+)", msg)
    if m:
        return f"⏸️ No llegó a comprar {m[1]}: el precio se movió antes"
    m = re.match(r"✅ venta [\d.]+ (\S+) @ ([\d.]+) \(entrada ([\d.]+)\): ([+-]?\d+) bps", msg)
    if m:
        net = int(m[4]) / 100
        icon = "💰" if net > 0 else "🔻"
        word = "ganancia" if net > 0 else "pérdida"
        return f"{icon} Vendió {m[1]} a {fmt(float(m[2]))} (había comprado a {fmt(float(m[3]))}): {word} neta de {fmt(abs(net))} %"
    if msg.startswith("fin:"):
        return "🏁 El bot terminó la jornada"
    return None


def ingest_events(db: sqlite3.Connection, tail: Tail) -> None:
    today = time.strftime("%Y-%m-%d")
    rows, ts = [], getattr(tail, "last_ts", None)
    for line in tail.lines():
        m = re.match(r"(\d\d:\d\d:\d\d) (.*)", line)
        if m:
            ts = time.mktime(time.strptime(f"{today} {m.group(1)}", "%Y-%m-%d %H:%M:%S"))
            msg = m.group(2)
        elif ts is not None:
            msg = line.strip()
        else:
            continue
        text = friendly(msg)
        if text:
            rows.append((ts, text))
    tail.last_ts = ts
    if rows:
        db.executemany("INSERT INTO events VALUES (?,?)", rows)


def parse_ts(value: str) -> float:
    try:
        return time.mktime(time.strptime(value[:19], "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, TypeError):
        return time.time()


def rebuild_book(db: sqlite3.Connection, ops: list[dict]) -> None:
    fills = []
    for o in ops:
        ex = o.get("executed") or {}
        qty = float(ex.get("qty") or 0)
        if qty <= 0:
            continue
        fills.append((parse_ts(o.get("execution_date") or o.get("order_date")), o))
    fills.sort(key=lambda x: x[0])
    cash = {"ARS": 0.0, "USD": 0.0}
    holdings: dict[str, dict] = {}
    realized = {"ARS": 0.0, "USD": 0.0}
    rows = []
    steps = [(fills[0][0] - 60, 0.0, 0.0)] if fills else []
    for ts, o in fills:
        ex = o["executed"]
        sym, cur = o["symbol"], o.get("currency", "ARS")
        qty, price, amount = float(ex["qty"]), float(ex["price"]), float(ex["amount"])
        side = "buy" if o.get("type") == "Compra" else "sell"
        net_bps = None
        h = holdings.setdefault(sym, {"qty": 0.0, "cost": 0.0, "entry": 0.0, "currency": cur})
        if side == "buy":
            cash[cur] -= amount * (1 + FEE)
            h["cost"] += amount * (1 + FEE)
            h["qty"] += qty
            h["entry"] = price
        else:
            cash[cur] += amount * (1 - FEE)
            if h["qty"] > 0:
                unit_cost = h["cost"] / h["qty"]
                net_bps = (amount * (1 - FEE) / (unit_cost * qty) - 1) * 1e4
                realized[cur] += amount * (1 - FEE) - unit_cost * qty
                steps.append((ts, realized["ARS"], realized["USD"]))
                h["cost"] -= unit_cost * qty
            h["qty"] -= qty
        rows.append((o["order_id"], ts, sym, side, qty, price, amount, cur, o.get("status"), net_bps))
    db.execute("DELETE FROM trades")
    db.executemany("INSERT INTO trades VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    latest = {r[0]: r for r in db.execute("SELECT symbol, bid, lot, anchor FROM latest")}
    value = {"ARS": START["ARS"] + cash["ARS"], "USD": START["USD"] + cash["USD"]}
    db.execute("DELETE FROM positions")
    unrealized = {"ARS": 0.0, "USD": 0.0}
    for sym, h in holdings.items():
        if h["qty"] <= 1e-9:
            continue
        _, bid, lot, anchor = latest.get(sym, (sym, h["entry"], 1, h["entry"]))
        mv = h["qty"] * bid / (lot or 1)
        value[h["currency"]] += mv
        unrealized[h["currency"]] += mv - h["cost"]
        target = max(anchor or 0, h["entry"] * (1 + TARGET_BPS / 1e4))
        db.execute("INSERT INTO positions VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (sym, h["currency"], h["qty"], h["entry"], bid, mv, mv - h["cost"],
                    (mv / h["cost"] - 1) * 1e4 if h["cost"] else 0, target, (target / bid - 1) * 1e4 if bid else None))
    db.execute("DELETE FROM realized_hist")
    db.executemany("INSERT INTO realized_hist VALUES (?,?,?)",
                   steps + [(time.time(), realized["ARS"], realized["USD"])])
    db.execute("DELETE FROM pnl")
    for c in START:
        db.execute("INSERT INTO pnl VALUES (?,?,?,?)", (c, realized[c], unrealized[c], value[c] - START[c]))
    history(db, fills)


def history(db: sqlite3.Connection, fills: list[tuple[float, dict]]) -> None:
    if not fills:
        return
    symbols = {o["symbol"] for _, o in fills}
    prices: dict[str, tuple[list[float], list[float], int]] = {}
    for sym in symbols:
        rows = db.execute("SELECT ts, bid, lot FROM ticks WHERE symbol = ? ORDER BY ts", (sym,)).fetchall()
        if rows:
            prices[sym] = ([r[0] for r in rows], [r[1] for r in rows], rows[-1][2] or 1)
    start, now = fills[0][0] - 60, time.time()
    samples = [start + i * 20 for i in range(int((now - start) / 20) + 1)] + [now]
    out, i = [], 0
    cash = {"ARS": 0.0, "USD": 0.0}
    qty: dict[str, float] = {}
    cur_of: dict[str, str] = {}
    last_price: dict[str, float] = {}
    for t in samples:
        while i < len(fills) and fills[i][0] <= t:
            _, o = fills[i]
            ex, sym = o["executed"], o["symbol"]
            cur_of[sym] = o.get("currency", "ARS")
            amount, q = float(ex["amount"]), float(ex["qty"])
            if o.get("type") == "Compra":
                cash[cur_of[sym]] -= amount * (1 + FEE)
                qty[sym] = qty.get(sym, 0.0) + q
            else:
                cash[cur_of[sym]] += amount * (1 - FEE)
                qty[sym] = qty.get(sym, 0.0) - q
            last_price[sym] = float(ex["price"])
            i += 1
        value = {c: START[c] + cash[c] for c in START}
        for sym, q in qty.items():
            if q <= 1e-9:
                continue
            px, lot = last_price.get(sym, 0.0), 1
            if sym in prices:
                ts_list, bids, lot = prices[sym]
                k = bisect_right(ts_list, t) - 1
                if k >= 0:
                    px = bids[k]
            value[cur_of[sym]] += q * px / lot
        out.append((t, value["ARS"], value["USD"], value["ARS"] - START["ARS"], value["USD"] - START["USD"],
                    (value["ARS"] / START["ARS"] - 1) * 1e4, (value["USD"] / START["USD"] - 1) * 1e4))
    db.execute("DELETE FROM equity")
    db.executemany("INSERT OR REPLACE INTO equity VALUES (?,?,?,?,?,?,?)", out)


async def main() -> None:
    load_env()
    from mcpeers.iol.api import IOLApi, IOLApiError
    from trading.broker import Broker
    from trading.engine import retry

    STATE.mkdir(parents=True, exist_ok=True)
    shutil.copytree(Path(__file__).parent / "provisioning", STATE / "provisioning", dirs_exist_ok=True)
    db = connect()
    for table in ("ticks", "latest", "events"):
        db.execute(f"DELETE FROM {table}")
    ticks, events = Tail(STATE / "ticks.jsonl"), Tail(STATE / "aggressive.stdout")
    anchors: dict[str, tuple[float, float]] = {}
    last_api = 0.0
    async with IOLApi("real") as api:
        b = Broker(api)
        while True:
            ingest_ticks(db, ticks, anchors)
            ingest_events(db, events)
            if time.time() - last_api > 15:
                try:
                    rebuild_book(db, await retry(lambda: b.operations(days=1)))
                    db.execute("INSERT OR REPLACE INTO meta VALUES ('updated', ?)", (time.strftime("%H:%M:%S"),))
                except IOLApiError as exc:
                    print("operations:", exc, flush=True)
                last_api = time.time()
            publish(db)
            await anyio.sleep(3)


if __name__ == "__main__":
    anyio.run(main)
