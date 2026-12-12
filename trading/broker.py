from __future__ import annotations

import datetime as dt
import json
import os
import time
import uuid
from typing import Any

from mcpeers.iol.api import IOLApi, IOLApiError, cash_available, estimate_totals
from trading.env import STATE


def autonomous() -> bool:
    return os.environ.get("IOL_LIVE") == "1" and os.environ.get("TRADING_AUTONOMOUS") == "1"


def dry_run() -> bool:
    return os.environ.get("TRADING_DRY_RUN") == "1"


def log(kind: str, **data: Any) -> None:
    with (STATE / "orders.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": dt.datetime.now().isoformat(timespec="seconds"), "kind": kind, **data},
                           ensure_ascii=False, default=str) + "\n")


class Broker:
    def __init__(self, api: IOLApi) -> None:
        self.api = api

    async def cash(self) -> tuple[float, float]:
        b = await self.api.balances("AR")
        return cash_available(b, "ARS"), cash_available(b, "USD")

    async def positions(self) -> dict[str, float]:
        p = await self.api.positions("AR")
        out: dict[str, float] = {}
        for i in p.get("positions", []):
            symbol = str((i.get("instrument") or {}).get("symbol") or i.get("symbol") or "").upper()
            if symbol:
                out[symbol] = out.get(symbol, 0.0) + float(i.get("quantity") or 0)
        return out

    async def book(self, symbol: str, term: str = "T1") -> dict[str, Any]:
        return await self.api.depth(symbol, term=term)

    async def estimate(self, symbol: str, side: str, quantity: float, price: float, term: str = "T1") -> dict[str, Any]:
        body = self.api.order_body(symbol, side, quantity=quantity, limit_price=round(price, 2), settlement_term=term)
        return estimate_totals(await self.api.estimate_order(body), side)

    async def order(self, symbol: str, side: str, quantity: float, price: float | None = None, term: str = "T1",
                    reason: str = "") -> dict[str, Any]:
        if dry_run():
            limit = round(price, 2) if price is not None else None
            log("dry_order", symbol=symbol, side=side, quantity=quantity, price=limit, term=term, reason=reason)
            return {"order_id": f"dry-{uuid.uuid4().hex[:12]}", "dry_run": True}
        if not autonomous():
            raise PermissionError("Falta IOL_LIVE=1 y TRADING_AUTONOMOUS=1 en .env para operar solo")
        limit = round(price, 2) if price is not None else None
        body = self.api.order_body(symbol, side, quantity=quantity, limit_price=limit, settlement_term=term)
        try:
            result = await self.api.create_order(body, human_approved=True)
        except IOLApiError as exc:
            log("order_error", symbol=symbol, side=side, quantity=quantity, price=limit, term=term, reason=reason,
                error=str(exc), details=exc.details)
            raise
        log("order", symbol=symbol, side=side, quantity=quantity, price=limit, term=term, reason=reason, result=result)
        return result

    async def cancel(self, order_id: str) -> Any:
        if dry_run() or str(order_id).startswith("dry-"):
            return None
        if not autonomous():
            raise PermissionError("Falta IOL_LIVE=1 y TRADING_AUTONOMOUS=1 en .env para operar solo")
        result = await self.api.cancel_order(order_id, human_approved=True)
        log("cancel", order_id=order_id, result=result)
        return result

    async def operations(self, days: int = 2, **filters: Any) -> list[dict[str, Any]]:
        today = dt.date.today()
        return await self.api.operations((today - dt.timedelta(days=days)).isoformat(),
                                         (today + dt.timedelta(days=1)).isoformat(), **filters)

    async def wait_order(self, order_id: str, timeout: float = 10.0) -> dict[str, Any] | None:
        if str(order_id).startswith("dry-"):
            return None
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            try:
                ops = await self.operations(transaction_id=order_id)
            except IOLApiError as exc:
                if exc.status not in (429, 500, 502, 503, 504):
                    raise
                import anyio
                await anyio.sleep(1.5)
                continue
            match = [o for o in ops if str(o.get("order_id") or o.get("id") or o.get("transaction_id")) == str(order_id)]
            last = (match or ops or [None])[0]
            status = str((last or {}).get("status", "")).lower()
            if status in ("completed", "filled", "executed", "cancelled", "rejected", "failed", "terminada", "cancelada"):
                return last
            import anyio
            await anyio.sleep(1.0)
        return last
