from __future__ import annotations

import datetime as dt
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import anyio

from mcpeers.iol.api import IOLApiError
from trading.broker import Broker, log

FEE = 0.005
USD_LINES = {"AL30D", "GD30D", "AE38D", "AL41D", "GD35D", "SPYD", "IBITD", "GGALD", "YPFDD", "NVDAD", "AAPLD",
             "METAD", "QQQD", "MELID", "KOD", "MSFTD"}


def currency_of(symbol: str) -> str:
    return "USD" if symbol.upper() in USD_LINES else "ARS"


async def retry(fn: Callable[[], Awaitable[Any]], attempts: int = 6) -> Any:
    delay = 0.5
    for i in range(attempts):
        try:
            return await fn()
        except IOLApiError as exc:
            if exc.status not in (429, 500, 502, 503, 504) or i == attempts - 1:
                raise
            await anyio.sleep(delay)
            delay = min(delay * 2, 8.0)


@dataclass
class Book:
    symbol: str
    bid: float
    ask: float
    bid_size: float
    ask_size: float
    lot: int
    bid2: float = 0.0
    ask2: float = 0.0

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def spread_bps(self) -> float:
        return (self.ask - self.bid) / self.mid * 1e4 if self.mid else 0.0

    def unit(self, price: float) -> float:
        return price / self.lot


@dataclass
class State:
    ars: float
    usd: float
    positions: dict[str, float]
    books: dict[str, Book] = field(default_factory=dict)

    def value_in(self, currency: str) -> float:
        total = self.ars if currency == "ARS" else self.usd
        for sym, qty in self.positions.items():
            if currency_of(sym) == currency and sym in self.books:
                b = self.books[sym]
                total += qty * b.unit(b.bid)
        return total


class Engine:
    def __init__(self, broker: Broker, end: dt.datetime) -> None:
        self.b = broker
        self.end = end

    def time_left(self) -> float:
        return (self.end - dt.datetime.now()).total_seconds()

    async def book(self, symbol: str) -> Book | None:
        try:
            d = await retry(lambda: self.b.book(symbol))
        except IOLApiError:
            return None
        if not d.get("bids") or not d.get("asks"):
            return None
        bids, asks = d["bids"], d["asks"]
        bid, ask = bids[0], asks[0]
        bid2 = float(bids[1]["price"]) if len(bids) > 1 else 0.0
        ask2 = float(asks[1]["price"]) if len(asks) > 1 else 0.0
        return Book(symbol, float(bid["price"]), float(ask["price"]), float(bid.get("size") or 0),
                    float(ask.get("size") or 0), int(d.get("lot_size") or 1), bid2, ask2)

    async def state(self, symbols: list[str]) -> State:
        ars, usd = await retry(self.b.cash)
        positions = await retry(self.b.positions)
        st = State(ars, usd, positions)
        limiter = anyio.Semaphore(4)

        async def load(sym: str) -> None:
            async with limiter:
                bk = await self.book(sym)
                if bk:
                    st.books[sym] = bk

        async with anyio.create_task_group() as tg:
            for sym in set(symbols) | set(positions):
                tg.start_soon(load, sym)
        return st

    async def buy_fill(self, st: State, symbol: str, value: float, reason: str, slip_bps: float = 5) -> tuple[float, float]:
        bk = st.books.get(symbol) or await self.book(symbol)
        if not bk:
            return 0.0, 0.0
        price = math.floor(bk.ask * (1 + slip_bps / 1e4) * 100) / 100
        unit = bk.unit(price) * (1 + FEE)
        qty = int(value / unit / bk.lot) * bk.lot
        if bk.ask_size > 0 and slip_bps <= 5:
            top_qty = int(bk.ask_size / bk.lot) * bk.lot
            if 0 < top_qty < qty and top_qty * bk.unit(price) >= value * 0.25:
                qty = top_qty
        if qty <= 0:
            return 0.0, 0.0
        try:
            r = await retry(lambda: self.b.order(symbol, "buy", qty, price, reason=reason))
        except IOLApiError as exc:
            print(f"   ✗ compra {qty} {symbol}: {exc.message}")
            return 0.0, 0.0
        if r.get("dry_run"):
            print(f"   ◌ compra simulada {qty} {symbol} @ {price} ({reason})")
            return 0.0, 0.0
        oid = str(r.get("order_id"))
        op = await self.b.wait_order(oid, timeout=6)
        status = (op or {}).get("status")
        if status != "completed":
            try:
                await retry(lambda: self.b.cancel(oid))
            except IOLApiError:
                pass
            try:
                ops = await retry(lambda: self.b.operations(transaction_id=oid))
                match = [o for o in ops if str(o.get("order_id") or o.get("id") or o.get("transaction_id")) == oid]
                if match:
                    op = match[0]
            except IOLApiError:
                pass
            ex = (op or {}).get("executed") or {}
            ex_qty = float(ex.get("qty") or 0)
            if ex_qty > 0:
                ex_px = float(ex.get("price") or price)
                print(f"   ✓ compra {ex_qty:g} {symbol} @ {ex_px} ({reason})")
                return ex_qty, ex_px
            print(f"   ✗ compra {qty} {symbol} @ {price} quedó {status}: cancelada")
            return 0.0, 0.0
        ex = op["executed"]
        ex_qty, ex_px = float(ex["qty"]), float(ex["price"])
        print(f"   ✓ compra {ex_qty:g} {symbol} @ {ex_px} ({reason})")
        return ex_qty, ex_px

    async def buy_value(self, st: State, symbol: str, value: float, reason: str, slip_bps: float = 15) -> float:
        qty, _ = await self.buy_fill(st, symbol, value, reason, slip_bps=slip_bps)
        return qty

    async def sell_qty(self, st: State, symbol: str, qty: float, reason: str, slip_bps: float = 15) -> float:
        bk = st.books.get(symbol) or await self.book(symbol)
        if not bk or qty <= 0:
            return 0.0
        qty = int(qty / bk.lot) * bk.lot
        if qty <= 0:
            return 0.0
        price = math.ceil(bk.bid * (1 - slip_bps / 1e4) * 100) / 100
        try:
            r = await retry(lambda: self.b.order(symbol, "sell", qty, price, reason=reason))
        except IOLApiError as exc:
            print(f"   ✗ venta {qty} {symbol}: {exc.message}")
            return 0.0
        if r.get("dry_run"):
            print(f"   ◌ venta simulada {qty} {symbol} @ {price} ({reason})")
            return 0.0
        op = await self.b.wait_order(str(r.get("order_id")), timeout=6)
        if (op or {}).get("status") != "completed":
            try:
                await self.b.cancel(str(r.get("order_id")))
            except IOLApiError:
                pass
            print(f"   ✗ venta {qty} {symbol} @ {price} quedó {(op or {}).get('status')}: cancelada")
            return 0.0
        ex = op["executed"]
        print(f"   ✓ venta {ex['qty']} {symbol} @ {ex['price']} ({reason})")
        return float(ex["qty"])


def snapshot(st: State) -> str:
    pos = ", ".join(f"{s} {q:g}" for s, q in sorted(st.positions.items()) if q)
    return (f"ARS {st.ars:,.0f} · USD {st.usd:,.2f} · valor ARS {st.value_in('ARS'):,.0f} · valor USD "
            f"{st.value_in('USD'):,.2f} · {pos or 'sin posiciones'}")


__all__ = ["Engine", "State", "Book", "retry", "snapshot", "currency_of", "log"]
