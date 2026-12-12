from __future__ import annotations

import datetime as dt
import logging
import os
import time
import uuid

import anyio

from mcpeers.arbitrage.models import ArbConfig, ArbOpportunity, ExecutionReport, LegResult, OrderLeg
from mcpeers.iol.api import IOLApi, IOLApiError
from mcpeers.iol.client import OperationBlocked

log = logging.getLogger("mcpeers.arbitrage.executor")


def _date_window(api: IOLApi) -> tuple[str, str]:
    mock_day = os.environ.get("MOCK_TODAY")
    if mock_day:
        return mock_day, mock_day
    today = dt.date.today()
    start = today - dt.timedelta(days=7)
    end = today + dt.timedelta(days=1)
    if api.kind == "mock":
        mock_default = dt.date(2026, 12, 11)
        start = min(start, mock_default)
        end = max(end, mock_default)
    return start.isoformat(), end.isoformat()


async def _wait_for_fill(
    api: IOLApi,
    order_id: str,
    leg: OrderLeg,
    config: ArbConfig,
) -> tuple[str, float, float | None]:
    deadline = time.monotonic() + config.fill_timeout_s
    start_day, end_day = _date_window(api)
    while True:
        ops = await api.operations(start_day, end_day, transaction_id=order_id)
        if ops:
            op = ops[0]
            status = str(op.get("status", "pending")).lower()
            executed = op.get("executed") or {}
            qty = float(executed.get("quantity") or 0.0)
            price = executed.get("price")
            if status in ("completed", "filled", "executed"):
                return "completed", qty or float(leg.quantity), float(price) if price is not None else leg.limit_price
            if status in ("cancelled", "rejected", "failed"):
                return status, qty, float(price) if price is not None else None
        if time.monotonic() >= deadline:
            return "pending", 0.0, None
        await anyio.sleep(config.fill_poll_s)


async def execute_opportunity(
    api: IOLApi,
    opportunity: ArbOpportunity,
    config: ArbConfig,
    *,
    human_approved: bool = False,
) -> ExecutionReport:
    if config.dry_run:
        legs = tuple(
            LegResult(
                leg=leg,
                order_id=None,
                status="dry_run",
                executed_quantity=float(leg.quantity),
                executed_price=leg.limit_price,
            )
            for leg in opportunity.legs
        )
        return ExecutionReport(
            opportunity=opportunity,
            dry_run=True,
            success=True,
            legs=legs,
            realized_profit_ars=opportunity.expected_profit_ars,
        )

    results: list[LegResult] = []
    cancelled: list[str] = []
    residual: dict[str, float] = {}
    ars_delta = 0.0
    usd_delta = 0.0

    pair_group = {
        opportunity.buy_pair.ars_symbol.upper(): opportunity.buy_pair.ars_symbol.upper(),
        opportunity.buy_pair.usd_symbol.upper(): opportunity.buy_pair.ars_symbol.upper(),
        opportunity.sell_pair.ars_symbol.upper(): opportunity.sell_pair.ars_symbol.upper(),
        opportunity.sell_pair.usd_symbol.upper(): opportunity.sell_pair.ars_symbol.upper(),
    }

    for leg in opportunity.legs:
        body = api.order_body(
            leg.symbol,
            leg.side,
            quantity=leg.quantity,
            limit_price=leg.limit_price,
            market_id=leg.market_id,
            settlement_term=leg.settlement_term,
        )
        try:
            created = await api.create_order(
                body,
                human_approved=human_approved,
                idempotency_key=str(uuid.uuid4()),
            )
            order_id = str(created.get("order_id", ""))
            status, exec_qty, exec_price = await _wait_for_fill(api, order_id, leg, config)
        except (IOLApiError, OperationBlocked) as exc:
            log.error("leg %s %s %s failed: %s", leg.side, leg.quantity, leg.symbol, exc)
            results.append(LegResult(leg=leg, order_id=None, status="failed", error=str(exc)))
            return ExecutionReport(
                opportunity=opportunity,
                dry_run=False,
                success=False,
                legs=tuple(results),
                cancelled_orders=tuple(cancelled),
                residual_exposure=residual,
                realized_profit_ars=None,
                error=str(exc),
            )

        if status != "completed":
            if order_id and status == "pending":
                try:
                    await api.cancel_order(order_id, human_approved=human_approved)
                    cancelled.append(order_id)
                    status = "cancelled"
                except (IOLApiError, OperationBlocked) as cancel_exc:
                    log.warning("could not cancel pending order %s: %s", order_id, cancel_exc)
            results.append(
                LegResult(
                    leg=leg,
                    order_id=order_id or None,
                    status=status if status in ("pending", "cancelled") else "failed",
                    executed_quantity=exec_qty,
                    executed_price=exec_price,
                    error=f"pata no completada (estado={status})",
                )
            )
            return ExecutionReport(
                opportunity=opportunity,
                dry_run=False,
                success=False,
                legs=tuple(results),
                cancelled_orders=tuple(cancelled),
                residual_exposure=residual,
                realized_profit_ars=None,
                error=f"pata {leg.side} {leg.symbol} quedó en estado {status}",
            )

        sign = 1.0 if leg.side == "buy" else -1.0
        group_key = pair_group.get(leg.symbol.upper(), leg.symbol.upper())
        residual[group_key] = residual.get(group_key, 0.0) + sign * exec_qty
        if abs(residual[group_key]) < 1e-9:
            del residual[group_key]

        net = leg.expected_net
        if leg.currency == "ARS":
            ars_delta += -net if leg.side == "buy" else net
        else:
            usd_delta += -net if leg.side == "buy" else net

        results.append(
            LegResult(
                leg=leg,
                order_id=order_id or None,
                status="completed",
                executed_quantity=exec_qty,
                executed_price=exec_price,
            )
        )

    realized = None
    if opportunity.mode in ("cycle_4leg", "cycle_4leg_usd"):
        realized = round(ars_delta + usd_delta * opportunity.buy_usd_fx, 2)
    return ExecutionReport(
        opportunity=opportunity,
        dry_run=False,
        success=True,
        legs=tuple(results),
        cancelled_orders=tuple(cancelled),
        residual_exposure=residual,
        realized_profit_ars=realized,
    )
