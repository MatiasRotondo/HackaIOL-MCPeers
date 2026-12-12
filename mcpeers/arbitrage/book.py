from __future__ import annotations

from typing import Any

from mcpeers.arbitrage.models import BookLevel, OrderBook
from mcpeers.iol.api import IOLApi, IOLApiError


def _parse_levels(raw: Any, *, descending: bool) -> tuple[BookLevel, ...]:
    if not isinstance(raw, list):
        return ()
    levels: list[BookLevel] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        price = item.get("price") or item.get("precio")
        qty = item.get("quantity") or item.get("cantidad") or item.get("size") or item.get("volume")
        if price is None or qty is None:
            continue
        p, q = float(price), float(qty)
        if p > 0 and q > 0:
            levels.append(BookLevel(price=p, quantity=q))
    levels.sort(key=lambda lv: lv.price, reverse=descending)
    return tuple(levels)


def _lot_size(payload: dict[str, Any]) -> int:
    try:
        lot = int(payload.get("lot_size") or 1)
    except (TypeError, ValueError):
        return 1
    return lot if lot > 0 else 1


def parse_depth(symbol: str, payload: Any) -> OrderBook | None:
    if not isinstance(payload, dict):
        return None
    bids = _parse_levels(payload.get("bids") or payload.get("puntasCompra"), descending=True)
    asks = _parse_levels(payload.get("asks") or payload.get("puntasVenta"), descending=False)
    if not bids or not asks:
        return None
    return OrderBook(symbol=symbol.upper(), bids=bids, asks=asks, source="depth", lot_size=_lot_size(payload))


def parse_quote(symbol: str, payload: Any, fallback_qty: float = 100.0) -> OrderBook | None:
    if not isinstance(payload, dict):
        return None
    prices = payload.get("prices") if isinstance(payload.get("prices"), dict) else payload
    bid = prices.get("bid") or prices.get("compra") or prices.get("current") or prices.get("ultimoPrecio")
    ask = prices.get("ask") or prices.get("venta") or prices.get("current") or prices.get("ultimoPrecio")
    if not bid or not ask:
        return None
    b, a = float(bid), float(ask)
    if b <= 0 or a <= 0:
        return None
    return OrderBook(
        symbol=symbol.upper(),
        bids=(BookLevel(price=b, quantity=fallback_qty),),
        asks=(BookLevel(price=a, quantity=fallback_qty),),
        source="quote",
        lot_size=_lot_size(payload),
    )


async def fetch_book(
    api: IOLApi,
    symbol: str,
    *,
    market_id: str = "BCBA",
    term: str = "T1",
    fallback_qty: float = 100.0,
) -> OrderBook:
    try:
        raw_depth = await api.depth(symbol, market=market_id, term=term)
        book = parse_depth(symbol, raw_depth)
        if book is not None:
            return book
    except IOLApiError:
        pass
    raw_quote = await api.quote(symbol, market=market_id, term=term)
    book = parse_quote(symbol, raw_quote, fallback_qty=fallback_qty)
    if book is None:
        raise ValueError(f"Sin puntas válidas para {symbol}")
    return book


def vwap_for_quantity(levels: tuple[BookLevel, ...], quantity: float) -> tuple[float, float] | None:
    if quantity <= 0 or not levels:
        return None
    remaining = quantity
    cost = 0.0
    worst = levels[0].price
    for level in levels:
        take = min(remaining, level.quantity)
        cost += take * level.price
        worst = level.price
        remaining -= take
        if remaining <= 1e-9:
            return cost / quantity, worst
    return None


def max_depth_quantity(levels: tuple[BookLevel, ...]) -> float:
    return sum(level.quantity for level in levels)
