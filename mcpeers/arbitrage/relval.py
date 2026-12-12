from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from mcpeers.arbitrage.book import max_depth_quantity, vwap_for_quantity
from mcpeers.arbitrage.models import ArbConfig, ArbOpportunity, OrderLeg, PairSnapshot
from mcpeers.arbitrage.scanner import AccountState, _estimate_leg, _limit_price, _round_lot
from mcpeers.iol.api import IOLApi


@dataclass(frozen=True)
class PairDeviation:
    snapshot: PairSnapshot
    mid_fx: float
    deviation_bps: float


def compute_deviations(snapshots: list[PairSnapshot]) -> tuple[float, list[PairDeviation]]:
    if len(snapshots) < 2:
        return 0.0, []
    mids: list[tuple[PairSnapshot, float]] = []
    for s in snapshots:
        if not (s.ars_book.best_bid and s.ars_book.best_ask and s.usd_book.best_bid and s.usd_book.best_ask):
            continue
        ars_mid = (s.ars_book.best_bid + s.ars_book.best_ask) / 2.0
        usd_mid = (s.usd_book.best_bid + s.usd_book.best_ask) / 2.0
        if usd_mid > 0:
            mids.append((s, ars_mid / usd_mid))
    if len(mids) < 2:
        return 0.0, []
    median_fx = statistics.median(fx for _, fx in mids)
    devs = [
        PairDeviation(snapshot=s, mid_fx=fx, deviation_bps=(fx / median_fx - 1.0) * 10_000.0)
        for s, fx in mids
    ]
    devs.sort(key=lambda d: d.deviation_bps)
    return median_fx, devs


async def find_relval_opportunities(
    api: IOLApi,
    config: ArbConfig,
    snapshots: list[PairSnapshot],
    account: AccountState,
) -> list[ArbOpportunity]:
    if not config.enable_layer2:
        return []
    median_fx, devs = compute_deviations(snapshots)
    if not devs or median_fx <= 0:
        return []

    opportunities: list[ArbOpportunity] = []
    by_ars = {d.snapshot.pair.ars_symbol.upper(): d for d in devs}
    cheapest = devs[0]

    for dev in reversed(devs):
        pair = dev.snapshot.pair
        sym = pair.ars_symbol.upper()
        held_qty = int(math.floor(account.holdings.get(sym, 0.0)))
        if held_qty < pair.min_lot:
            continue
        sell_qty = _round_lot(min(held_qty, max_depth_quantity(dev.snapshot.ars_book.bids)), pair.min_lot)
        if sell_qty <= 0:
            continue
        vwap_sell = vwap_for_quantity(dev.snapshot.ars_book.bids, sell_qty)
        if not vwap_sell:
            continue
        avg_price = account.average_prices.get(sym) or vwap_sell[0]
        pnl_bps = (vwap_sell[0] / avg_price - 1.0) * 10_000.0

        leg_sell, est_sell = await _estimate_leg(
            api,
            OrderLeg(
                symbol=pair.ars_symbol,
                side="sell",
                quantity=sell_qty,
                limit_price=_limit_price(vwap_sell[1], "sell", config.max_slippage_bps),
                currency="ARS",
                market_id=pair.market_id,
                settlement_term=pair.settlement_term,
            ),
        )
        if not est_sell.get("valid", True):
            continue
        gross_sell = leg_sell.quantity * leg_sell.limit_price
        fee_bps = (leg_sell.expected_fees / gross_sell) * 10_000.0 if gross_sell > 0 else 0.0
        net_pnl_bps = pnl_bps - fee_bps

        reason = ""
        if pnl_bps <= -config.relval_stop_loss_bps:
            reason = "stop_loss"
        elif net_pnl_bps >= config.relval_take_profit_bps:
            reason = "take_profit"
        elif dev.deviation_bps >= -config.relval_exit_bps and net_pnl_bps >= config.min_net_spread_bps:
            reason = "mean_reversion"

        if not reason:
            continue

        cost_basis = avg_price * sell_qty / dev.snapshot.ars_book.lot_size
        expected_profit = leg_sell.expected_net - cost_basis
        opportunities.append(
            ArbOpportunity(
                mode="relval_ars",
                buy_pair=cheapest.snapshot.pair,
                sell_pair=pair,
                buy_usd_fx=cheapest.mid_fx,
                sell_usd_fx=dev.mid_fx,
                gross_spread_bps=round(pnl_bps, 2),
                net_spread_bps=round(net_pnl_bps, 2),
                expected_profit_ars=round(expected_profit, 2),
                capital_ars=round(cost_basis, 2),
                legs=(leg_sell,),
                reason=reason,
            )
        )

    if opportunities:
        opportunities.sort(key=lambda o: (o.reason == "stop_loss", o.net_spread_bps), reverse=True)
        return opportunities

    if cheapest.deviation_bps > -config.relval_entry_bps:
        return []

    total_exposure = 0.0
    for sym, dev in by_ars.items():
        qty = account.holdings.get(sym, 0.0)
        if qty > 0 and dev.snapshot.ars_book.best_bid:
            total_exposure += qty * dev.snapshot.ars_book.best_bid

    cheap_pair = cheapest.snapshot.pair
    cheap_sym = cheap_pair.ars_symbol.upper()
    current_pos = account.holdings.get(cheap_sym, 0.0) * (cheapest.snapshot.ars_book.best_bid or 0.0)
    usable_ars = max(0.0, account.cash_ars - config.min_cash_ars_floor)
    room_pos = max(0.0, config.relval_max_position_ars - current_pos)
    room_total = max(0.0, config.relval_max_total_ars - total_exposure)
    budget_ars = min(config.max_notional_ars, usable_ars, room_pos, room_total)
    if budget_ars <= 0 or not cheapest.snapshot.ars_book.best_ask:
        return []

    max_qty = min(
        max_depth_quantity(cheapest.snapshot.ars_book.asks),
        budget_ars / (cheapest.snapshot.ars_book.unit_ask * 1.015),
    )
    qty = _round_lot(max_qty, cheap_pair.min_lot)
    if qty <= 0:
        return []

    vwap_buy = vwap_for_quantity(cheapest.snapshot.ars_book.asks, qty)
    if not vwap_buy:
        return []

    leg_buy, est_buy = await _estimate_leg(
        api,
        OrderLeg(
            symbol=cheap_pair.ars_symbol,
            side="buy",
            quantity=qty,
            limit_price=_limit_price(vwap_buy[1], "buy", config.max_slippage_bps),
            currency="ARS",
            market_id=cheap_pair.market_id,
            settlement_term=cheap_pair.settlement_term,
        ),
    )
    if not est_buy.get("valid", True) or leg_buy.expected_net > usable_ars:
        return []

    gross_buy = leg_buy.quantity * leg_buy.limit_price
    one_way_fee_bps = (leg_buy.expected_fees / gross_buy) * 10_000.0 if gross_buy > 0 else 0.0
    roundtrip_fee_bps = 2.0 * one_way_fee_bps
    expected_reversion_bps = -cheapest.deviation_bps
    net_edge_bps = expected_reversion_bps - roundtrip_fee_bps
    if net_edge_bps < config.min_net_spread_bps:
        return []

    expected_profit_ars = leg_buy.expected_net * (net_edge_bps / 10_000.0)
    richest = devs[-1]
    return [
        ArbOpportunity(
            mode="relval_ars",
            buy_pair=cheap_pair,
            sell_pair=richest.snapshot.pair,
            buy_usd_fx=cheapest.mid_fx,
            sell_usd_fx=richest.mid_fx,
            gross_spread_bps=round(expected_reversion_bps, 2),
            net_spread_bps=round(net_edge_bps, 2),
            expected_profit_ars=round(expected_profit_ars, 2),
            capital_ars=round(leg_buy.expected_net, 2),
            legs=(leg_buy,),
            reason="entry_cheap_fx",
        )
    ]
