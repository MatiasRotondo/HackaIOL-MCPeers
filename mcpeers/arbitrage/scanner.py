from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any

import anyio

from mcpeers.arbitrage.book import fetch_book, max_depth_quantity, vwap_for_quantity
from mcpeers.arbitrage.models import (
    ArbConfig,
    ArbOpportunity,
    AssetPair,
    OrderBook,
    OrderLeg,
    PairSnapshot,
)
from mcpeers.iol.api import IOLApi, IOLApiError

log = logging.getLogger("mcpeers.arbitrage.scanner")


@dataclass(frozen=True)
class AccountState:
    cash_ars: float
    cash_usd: float
    holdings: dict[str, float]
    average_prices: dict[str, float]


def _extract_available(payload: Any) -> float:
    if not isinstance(payload, dict):
        return 0.0
    if "available" in payload and payload["available"] is not None:
        return float(payload["available"])
    return 0.0


def _extract_positions(payload: Any) -> tuple[dict[str, float], dict[str, float]]:
    holdings: dict[str, float] = {}
    avg_prices: dict[str, float] = {}
    items = payload.get("positions", []) if isinstance(payload, dict) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol", "")).upper()
        qty = float(item.get("quantity") or 0.0)
        avg = float(item.get("average_price") or item.get("ppc") or item.get("last_price") or 0.0)
        if symbol and qty > 0:
            holdings[symbol] = holdings.get(symbol, 0.0) + qty
            if avg > 0:
                avg_prices[symbol] = avg
    return holdings, avg_prices


async def fetch_account_state(api: IOLApi) -> AccountState:
    results: dict[str, Any] = {}

    async def load_ar() -> None:
        results["ar"] = await api.balances("AR")

    async def load_us() -> None:
        try:
            results["us"] = await api.balances("US")
        except IOLApiError:
            results["us"] = {"available": 0.0}

    async def load_pos() -> None:
        results["pos"] = await api.positions("AR")

    async with anyio.create_task_group() as tg:
        tg.start_soon(load_ar)
        tg.start_soon(load_us)
        tg.start_soon(load_pos)

    holdings, avg_prices = _extract_positions(results.get("pos"))
    return AccountState(
        cash_ars=_extract_available(results.get("ar")),
        cash_usd=_extract_available(results.get("us")),
        holdings=holdings,
        average_prices=avg_prices,
    )


async def scan_snapshots(api: IOLApi, pairs: tuple[AssetPair, ...], *, fallback_qty: float = 100.0) -> list[PairSnapshot]:
    books: dict[tuple[str, str, str], OrderBook] = {}
    unique_keys = {
        (sym, p.market_id, p.settlement_term)
        for p in pairs
        for sym in (p.ars_symbol.upper(), p.usd_symbol.upper())
    }

    async def load_one(symbol: str, market_id: str, term: str) -> None:
        try:
            books[(symbol, market_id, term)] = await fetch_book(
                api, symbol, market_id=market_id, term=term, fallback_qty=fallback_qty
            )
        except (IOLApiError, ValueError) as exc:
            log.warning("skipping %s (%s/%s): %s", symbol, market_id, term, exc)

    async with anyio.create_task_group() as tg:
        for sym, market_id, term in unique_keys:
            tg.start_soon(load_one, sym, market_id, term)

    snapshots: list[PairSnapshot] = []
    for pair in pairs:
        ars_book = books.get((pair.ars_symbol.upper(), pair.market_id, pair.settlement_term))
        usd_book = books.get((pair.usd_symbol.upper(), pair.market_id, pair.settlement_term))
        if not ars_book or not usd_book:
            continue
        if not ars_book.best_ask or not ars_book.best_bid or not usd_book.best_ask or not usd_book.best_bid:
            continue
        buy_usd_fx = ars_book.best_ask / usd_book.best_bid
        sell_usd_fx = ars_book.best_bid / usd_book.best_ask
        snapshots.append(
            PairSnapshot(
                pair=pair,
                ars_book=ars_book,
                usd_book=usd_book,
                buy_usd_fx=buy_usd_fx,
                sell_usd_fx=sell_usd_fx,
            )
        )
    return snapshots


def _round_lot(quantity: float, min_lot: int) -> int:
    if quantity <= 0 or min_lot <= 0:
        return 0
    return int(math.floor(quantity / min_lot)) * min_lot


def _limit_price(worst_price: float, side: str, max_slippage_bps: float) -> float:
    factor = 1.0 + max_slippage_bps / 10_000.0 if side == "buy" else 1.0 - max_slippage_bps / 10_000.0
    return round(worst_price * factor, 4)


async def _estimate_leg(api: IOLApi, leg: OrderLeg) -> tuple[OrderLeg, dict[str, Any]]:
    body = api.order_body(
        leg.symbol,
        leg.side,
        quantity=leg.quantity,
        limit_price=leg.limit_price,
        market_id=leg.market_id,
        settlement_term=leg.settlement_term,
    )
    est = await api.estimate_order(body)
    updated = OrderLeg(
        symbol=leg.symbol,
        side=leg.side,
        quantity=leg.quantity,
        limit_price=leg.limit_price,
        currency=leg.currency,
        market_id=leg.market_id,
        settlement_term=leg.settlement_term,
        expected_fees=float(est.get("total_fees") or 0.0),
        expected_net=float(est.get("net_amount") or 0.0),
    )
    return updated, est


async def _build_cycle_4leg(
    api: IOLApi,
    config: ArbConfig,
    buy_snap: PairSnapshot,
    sell_snap: PairSnapshot,
    account: AccountState,
    gross_spread_bps: float,
) -> ArbOpportunity | None:
    usable_ars = max(0.0, account.cash_ars - config.min_cash_ars_floor)
    budget_ars = min(config.max_notional_ars, usable_ars)
    if budget_ars <= 0:
        return None

    buy_pair = buy_snap.pair
    sell_pair = sell_snap.pair
    max_buy_qty = min(
        max_depth_quantity(buy_snap.ars_book.asks),
        max_depth_quantity(buy_snap.usd_book.bids),
        budget_ars / (buy_snap.ars_book.best_ask * 1.015),
    )
    q_buy_max = _round_lot(max_buy_qty, buy_pair.min_lot)
    if q_buy_max <= 0:
        return None

    best_opp: ArbOpportunity | None = None
    best_score = -1.0
    attempts = 0
    q_buy = q_buy_max
    while q_buy > 0 and attempts < 6:
        attempts += 1
        vwap1 = vwap_for_quantity(buy_snap.ars_book.asks, q_buy)
        vwap2 = vwap_for_quantity(buy_snap.usd_book.bids, q_buy)
        if not vwap1 or not vwap2:
            q_buy -= buy_pair.min_lot
            continue

        leg1_raw = OrderLeg(
            symbol=buy_pair.ars_symbol,
            side="buy",
            quantity=q_buy,
            limit_price=_limit_price(vwap1[1], "buy", config.max_slippage_bps),
            currency="ARS",
            market_id=buy_pair.market_id,
            settlement_term=buy_pair.settlement_term,
        )
        leg2_raw = OrderLeg(
            symbol=buy_pair.usd_symbol,
            side="sell",
            quantity=q_buy,
            limit_price=_limit_price(vwap2[1], "sell", config.max_slippage_bps),
            currency="USD",
            market_id=buy_pair.market_id,
            settlement_term=buy_pair.settlement_term,
        )

        leg1, est1 = await _estimate_leg(api, leg1_raw)
        if not est1.get("valid", True) or leg1.expected_net > usable_ars:
            q_buy -= buy_pair.min_lot
            continue
        leg2, _ = await _estimate_leg(api, leg2_raw)
        usd_proceeds = leg2.expected_net
        if usd_proceeds <= 0:
            q_buy -= buy_pair.min_lot
            continue

        usable_usd_sweep = min(max(0.0, account.cash_usd - config.min_cash_usd_floor), sell_snap.usd_book.best_ask * 1.05)
        usd_available = usd_proceeds + usable_usd_sweep
        max_sell_qty = min(
            max_depth_quantity(sell_snap.usd_book.asks),
            max_depth_quantity(sell_snap.ars_book.bids),
            usd_available / (sell_snap.usd_book.best_ask * 1.005),
        )
        q_sell = _round_lot(max_sell_qty, sell_pair.min_lot)
        while q_sell > 0:
            vwap3 = vwap_for_quantity(sell_snap.usd_book.asks, q_sell)
            vwap4 = vwap_for_quantity(sell_snap.ars_book.bids, q_sell)
            if not vwap3 or not vwap4:
                q_sell -= sell_pair.min_lot
                continue
            leg3_raw = OrderLeg(
                symbol=sell_pair.usd_symbol,
                side="buy",
                quantity=q_sell,
                limit_price=_limit_price(vwap3[1], "buy", config.max_slippage_bps),
                currency="USD",
                market_id=sell_pair.market_id,
                settlement_term=sell_pair.settlement_term,
            )
            leg3, _ = await _estimate_leg(api, leg3_raw)
            if leg3.expected_net <= usd_available + 1e-6:
                leg4_raw = OrderLeg(
                    symbol=sell_pair.ars_symbol,
                    side="sell",
                    quantity=q_sell,
                    limit_price=_limit_price(vwap4[1], "sell", config.max_slippage_bps),
                    currency="ARS",
                    market_id=sell_pair.market_id,
                    settlement_term=sell_pair.settlement_term,
                )
                leg4, _ = await _estimate_leg(api, leg4_raw)
                usd_delta = usd_proceeds - leg3.expected_net
                utilization = min(1.0, leg3.expected_net / usd_proceeds)
                expected_profit_ars = (leg4.expected_net - leg1.expected_net) + usd_delta * buy_snap.buy_usd_fx
                net_spread_bps = (expected_profit_ars / leg1.expected_net) * 10_000.0
                if net_spread_bps >= config.min_net_spread_bps and expected_profit_ars > 0:
                    score = net_spread_bps * utilization
                    if score > best_score:
                        best_score = score
                        best_opp = ArbOpportunity(
                            mode="cycle_4leg",
                            buy_pair=buy_pair,
                            sell_pair=sell_pair,
                            buy_usd_fx=buy_snap.buy_usd_fx,
                            sell_usd_fx=sell_snap.sell_usd_fx,
                            gross_spread_bps=round(gross_spread_bps, 2),
                            net_spread_bps=round(net_spread_bps, 2),
                            expected_profit_ars=round(expected_profit_ars, 2),
                            capital_ars=round(leg1.expected_net, 2),
                            legs=(leg1, leg2, leg3, leg4),
                        )
                break
            q_sell -= sell_pair.min_lot
        if best_opp is not None and (best_opp.legs[2].expected_net / usd_proceeds) >= 0.92:
            break
        q_buy -= buy_pair.min_lot
    return best_opp


async def _build_cycle_4leg_usd(
    api: IOLApi,
    config: ArbConfig,
    buy_snap: PairSnapshot,
    sell_snap: PairSnapshot,
    account: AccountState,
    gross_spread_bps: float,
) -> ArbOpportunity | None:
    usable_usd = max(0.0, account.cash_usd - config.min_cash_usd_floor)
    budget_usd = min(config.max_notional_ars / buy_snap.buy_usd_fx, usable_usd)
    if budget_usd <= 0:
        return None

    buy_pair = buy_snap.pair
    sell_pair = sell_snap.pair
    max_sell_qty = min(
        max_depth_quantity(sell_snap.usd_book.asks),
        max_depth_quantity(sell_snap.ars_book.bids),
        budget_usd / (sell_snap.usd_book.best_ask * 1.015),
    )
    q_sell_max = _round_lot(max_sell_qty, sell_pair.min_lot)
    if q_sell_max <= 0:
        return None

    best_opp: ArbOpportunity | None = None
    best_score = -1.0
    attempts = 0
    q_sell = q_sell_max
    while q_sell > 0 and attempts < 6:
        attempts += 1
        vwap1 = vwap_for_quantity(sell_snap.usd_book.asks, q_sell)
        vwap2 = vwap_for_quantity(sell_snap.ars_book.bids, q_sell)
        if not vwap1 or not vwap2:
            q_sell -= sell_pair.min_lot
            continue
        leg1, est1 = await _estimate_leg(
            api,
            OrderLeg(
                symbol=sell_pair.usd_symbol,
                side="buy",
                quantity=q_sell,
                limit_price=_limit_price(vwap1[1], "buy", config.max_slippage_bps),
                currency="USD",
                market_id=sell_pair.market_id,
                settlement_term=sell_pair.settlement_term,
            ),
        )
        if not est1.get("valid", True) or leg1.expected_net > usable_usd:
            q_sell -= sell_pair.min_lot
            continue
        leg2, _ = await _estimate_leg(
            api,
            OrderLeg(
                symbol=sell_pair.ars_symbol,
                side="sell",
                quantity=q_sell,
                limit_price=_limit_price(vwap2[1], "sell", config.max_slippage_bps),
                currency="ARS",
                market_id=sell_pair.market_id,
                settlement_term=sell_pair.settlement_term,
            ),
        )
        ars_proceeds = leg2.expected_net
        if ars_proceeds <= 0:
            q_sell -= sell_pair.min_lot
            continue
        max_buy_qty = min(
            max_depth_quantity(buy_snap.ars_book.asks),
            max_depth_quantity(buy_snap.usd_book.bids),
            ars_proceeds / (buy_snap.ars_book.best_ask * 1.005),
        )
        q_buy = _round_lot(max_buy_qty, buy_pair.min_lot)
        while q_buy > 0:
            vwap3 = vwap_for_quantity(buy_snap.ars_book.asks, q_buy)
            vwap4 = vwap_for_quantity(buy_snap.usd_book.bids, q_buy)
            if not vwap3 or not vwap4:
                q_buy -= buy_pair.min_lot
                continue
            leg3, _ = await _estimate_leg(
                api,
                OrderLeg(
                    symbol=buy_pair.ars_symbol,
                    side="buy",
                    quantity=q_buy,
                    limit_price=_limit_price(vwap3[1], "buy", config.max_slippage_bps),
                    currency="ARS",
                    market_id=buy_pair.market_id,
                    settlement_term=buy_pair.settlement_term,
                ),
            )
            if leg3.expected_net <= ars_proceeds + 1e-6:
                leg4, _ = await _estimate_leg(
                    api,
                    OrderLeg(
                        symbol=buy_pair.usd_symbol,
                        side="sell",
                        quantity=q_buy,
                        limit_price=_limit_price(vwap4[1], "sell", config.max_slippage_bps),
                        currency="USD",
                        market_id=buy_pair.market_id,
                        settlement_term=buy_pair.settlement_term,
                    ),
                )
                ars_residual = max(0.0, ars_proceeds - leg3.expected_net)
                usd_profit = leg4.expected_net - leg1.expected_net
                expected_profit_ars = usd_profit * buy_snap.buy_usd_fx + ars_residual
                capital_ars = leg1.expected_net * buy_snap.buy_usd_fx
                net_spread_bps = (expected_profit_ars / capital_ars) * 10_000.0
                utilization = min(1.0, leg3.expected_net / ars_proceeds)
                if net_spread_bps >= config.min_net_spread_bps and expected_profit_ars > 0:
                    score = net_spread_bps * utilization
                    if score > best_score:
                        best_score = score
                        best_opp = ArbOpportunity(
                            mode="cycle_4leg_usd",
                            buy_pair=buy_pair,
                            sell_pair=sell_pair,
                            buy_usd_fx=buy_snap.buy_usd_fx,
                            sell_usd_fx=sell_snap.sell_usd_fx,
                            gross_spread_bps=round(gross_spread_bps, 2),
                            net_spread_bps=round(net_spread_bps, 2),
                            expected_profit_ars=round(expected_profit_ars, 2),
                            capital_ars=round(capital_ars, 2),
                            legs=(leg1, leg2, leg3, leg4),
                        )
                break
            q_buy -= buy_pair.min_lot
        if best_opp is not None and (best_opp.legs[2].expected_net / ars_proceeds) >= 0.92:
            break
        q_sell -= sell_pair.min_lot
    return best_opp


async def _build_inventory_2leg(
    api: IOLApi,
    config: ArbConfig,
    buy_snap: PairSnapshot,
    sell_snap: PairSnapshot,
    account: AccountState,
    gross_spread_bps: float,
) -> ArbOpportunity | None:
    buy_pair = buy_snap.pair
    sell_pair = sell_snap.pair
    usable_ars = max(0.0, account.cash_ars - config.min_cash_ars_floor)
    budget_ars = min(config.max_notional_ars, usable_ars)

    held_buy_usd = account.holdings.get(buy_pair.usd_symbol.upper(), 0.0)
    if held_buy_usd > 0 and budget_ars > 0:
        max_qty = min(
            held_buy_usd,
            max_depth_quantity(buy_snap.ars_book.asks),
            max_depth_quantity(buy_snap.usd_book.bids),
            budget_ars / (buy_snap.ars_book.best_ask * 1.015),
        )
        qty = _round_lot(max_qty, buy_pair.min_lot)
        if qty > 0:
            vwap1 = vwap_for_quantity(buy_snap.ars_book.asks, qty)
            vwap2 = vwap_for_quantity(buy_snap.usd_book.bids, qty)
            if vwap1 and vwap2:
                leg1, est1 = await _estimate_leg(
                    api,
                    OrderLeg(
                        symbol=buy_pair.ars_symbol,
                        side="buy",
                        quantity=qty,
                        limit_price=_limit_price(vwap1[1], "buy", config.max_slippage_bps),
                        currency="ARS",
                        market_id=buy_pair.market_id,
                        settlement_term=buy_pair.settlement_term,
                    ),
                )
                leg2, est2 = await _estimate_leg(
                    api,
                    OrderLeg(
                        symbol=buy_pair.usd_symbol,
                        side="sell",
                        quantity=qty,
                        limit_price=_limit_price(vwap2[1], "sell", config.max_slippage_bps),
                        currency="USD",
                        market_id=buy_pair.market_id,
                        settlement_term=buy_pair.settlement_term,
                    ),
                )
                if est1.get("valid", True) and est2.get("valid", True) and leg1.expected_net <= usable_ars:
                    usd_value_ars = leg2.expected_net * sell_snap.sell_usd_fx
                    expected_profit_ars = usd_value_ars - leg1.expected_net
                    net_spread_bps = (expected_profit_ars / leg1.expected_net) * 10_000.0
                    if net_spread_bps >= config.min_net_spread_bps and expected_profit_ars > 0:
                        return ArbOpportunity(
                            mode="inventory_2leg",
                            buy_pair=buy_pair,
                            sell_pair=sell_pair,
                            buy_usd_fx=buy_snap.buy_usd_fx,
                            sell_usd_fx=sell_snap.sell_usd_fx,
                            gross_spread_bps=round(gross_spread_bps, 2),
                            net_spread_bps=round(net_spread_bps, 2),
                            expected_profit_ars=round(expected_profit_ars, 2),
                            capital_ars=round(leg1.expected_net, 2),
                            legs=(leg1, leg2),
                        )

    held_sell_ars = account.holdings.get(sell_pair.ars_symbol.upper(), 0.0)
    if held_sell_ars > 0 and account.cash_usd > 0:
        max_usd_budget = min(account.cash_usd, config.max_notional_ars / buy_snap.buy_usd_fx)
        max_qty = min(
            held_sell_ars,
            max_depth_quantity(sell_snap.usd_book.asks),
            max_depth_quantity(sell_snap.ars_book.bids),
            max_usd_budget / (sell_snap.usd_book.best_ask * 1.015),
        )
        qty = _round_lot(max_qty, sell_pair.min_lot)
        if qty > 0:
            vwap1 = vwap_for_quantity(sell_snap.usd_book.asks, qty)
            vwap2 = vwap_for_quantity(sell_snap.ars_book.bids, qty)
            if vwap1 and vwap2:
                leg1, est1 = await _estimate_leg(
                    api,
                    OrderLeg(
                        symbol=sell_pair.usd_symbol,
                        side="buy",
                        quantity=qty,
                        limit_price=_limit_price(vwap1[1], "buy", config.max_slippage_bps),
                        currency="USD",
                        market_id=sell_pair.market_id,
                        settlement_term=sell_pair.settlement_term,
                    ),
                )
                leg2, est2 = await _estimate_leg(
                    api,
                    OrderLeg(
                        symbol=sell_pair.ars_symbol,
                        side="sell",
                        quantity=qty,
                        limit_price=_limit_price(vwap2[1], "sell", config.max_slippage_bps),
                        currency="ARS",
                        market_id=sell_pair.market_id,
                        settlement_term=sell_pair.settlement_term,
                    ),
                )
                if est1.get("valid", True) and est2.get("valid", True) and leg1.expected_net <= account.cash_usd:
                    usd_cost_ars = leg1.expected_net * buy_snap.buy_usd_fx
                    expected_profit_ars = leg2.expected_net - usd_cost_ars
                    net_spread_bps = (expected_profit_ars / usd_cost_ars) * 10_000.0
                    if net_spread_bps >= config.min_net_spread_bps and expected_profit_ars > 0:
                        return ArbOpportunity(
                            mode="inventory_2leg",
                            buy_pair=buy_pair,
                            sell_pair=sell_pair,
                            buy_usd_fx=buy_snap.buy_usd_fx,
                            sell_usd_fx=sell_snap.sell_usd_fx,
                            gross_spread_bps=round(gross_spread_bps, 2),
                            net_spread_bps=round(net_spread_bps, 2),
                            expected_profit_ars=round(expected_profit_ars, 2),
                            capital_ars=round(usd_cost_ars, 2),
                            legs=(leg1, leg2),
                        )
    return None


async def find_opportunities(
    api: IOLApi,
    config: ArbConfig,
    snapshots: list[PairSnapshot],
    account: AccountState,
) -> list[ArbOpportunity]:
    opportunities: list[ArbOpportunity] = []
    for buy_snap in snapshots:
        for sell_snap in snapshots:
            if buy_snap.pair.ars_symbol == sell_snap.pair.ars_symbol:
                continue
            gross_spread_bps = (sell_snap.sell_usd_fx / buy_snap.buy_usd_fx - 1.0) * 10_000.0
            if gross_spread_bps <= config.min_net_spread_bps:
                continue
            if config.mode in ("inventory", "auto"):
                opp_inv = await _build_inventory_2leg(api, config, buy_snap, sell_snap, account, gross_spread_bps)
                if opp_inv:
                    opportunities.append(opp_inv)
            if config.mode in ("cycle", "auto"):
                opp_cyc = await _build_cycle_4leg(api, config, buy_snap, sell_snap, account, gross_spread_bps)
                if opp_cyc:
                    opportunities.append(opp_cyc)
                opp_usd = await _build_cycle_4leg_usd(api, config, buy_snap, sell_snap, account, gross_spread_bps)
                if opp_usd:
                    opportunities.append(opp_usd)
    opportunities.sort(key=lambda o: (o.net_spread_bps, o.expected_profit_ars), reverse=True)
    return opportunities
