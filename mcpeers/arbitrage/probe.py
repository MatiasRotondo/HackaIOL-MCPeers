from __future__ import annotations

from dataclasses import dataclass

from mcpeers.arbitrage.book import fetch_book
from mcpeers.arbitrage.models import AssetPair
from mcpeers.arbitrage.relval import compute_deviations
from mcpeers.arbitrage.scanner import AccountState, fetch_account_state, scan_snapshots
from mcpeers.iol.api import IOLApi, IOLApiError, estimate_totals


@dataclass(frozen=True)
class SimulatorDiagnostic:
    target: str
    kind: str
    account: AccountState
    active_pairs: tuple[str, ...]
    depth_supported: bool
    fee_bps_by_symbol: dict[str, float]
    t0_differs_from_t1: bool | None
    median_fx: float
    deviations_bps: dict[str, float]


async def diagnose_simulator(api: IOLApi, pairs: tuple[AssetPair, ...]) -> SimulatorDiagnostic:
    account = await fetch_account_state(api)
    snapshots = await scan_snapshots(api, pairs)
    depth_supported = any(s.ars_book.source == "depth" or s.usd_book.source == "depth" for s in snapshots)

    fee_bps: dict[str, float] = {}
    for snap in snapshots:
        sym = snap.pair.ars_symbol
        price = snap.ars_book.best_ask
        if not price:
            continue
        try:
            body = api.order_body(
                sym,
                "buy",
                quantity=snap.pair.min_lot,
                limit_price=price,
                market_id=snap.pair.market_id,
                settlement_term=snap.pair.settlement_term,
            )
            est = await api.estimate_order(body)
            totals = estimate_totals(est, "buy")
            gross, fees = totals["gross_amount"], totals["total_fees"]
            if gross > 0:
                fee_bps[sym] = round((fees / gross) * 10_000.0, 2)
        except IOLApiError:
            continue

    t0_differs: bool | None = None
    if snapshots:
        sample = snapshots[0].pair
        try:
            b_t0 = await fetch_book(api, sample.ars_symbol, market_id=sample.market_id, term="T0")
            b_t1 = await fetch_book(api, sample.ars_symbol, market_id=sample.market_id, term="T1")
            t0_differs = (b_t0.best_bid != b_t1.best_bid) or (b_t0.best_ask != b_t1.best_ask)
        except (IOLApiError, ValueError):
            t0_differs = None

    median_fx, devs = compute_deviations(snapshots)
    dev_map = {d.snapshot.pair.ars_symbol: round(d.deviation_bps, 2) for d in devs}

    return SimulatorDiagnostic(
        target=api.target,
        kind=api.kind,
        account=account,
        active_pairs=tuple(f"{s.pair.ars_symbol}/{s.pair.usd_symbol}" for s in snapshots),
        depth_supported=depth_supported,
        fee_bps_by_symbol=fee_bps,
        t0_differs_from_t1=t0_differs,
        median_fx=round(median_fx, 2),
        deviations_bps=dev_map,
    )


def format_diagnostic(diag: SimulatorDiagnostic) -> str:
    lines = [
        f"Diagnóstico del simulador ({diag.target} → {diag.kind}):",
        f"  Saldo inicial: ARS {diag.account.cash_ars:,.2f} | USD {diag.account.cash_usd:,.2f}",
        f"  Posiciones:    {diag.account.holdings or 'ninguna'}",
        f"  Pares activos: {', '.join(diag.active_pairs) or 'ninguno'}",
        f"  Book /depth:   {'sí' if diag.depth_supported else 'no (usando fallback /quote)'}",
        f"  T0 ≠ T1:       {'sí' if diag.t0_differs_from_t1 else ('no' if diag.t0_differs_from_t1 is False else 'sin datos')}",
    ]
    if diag.fee_bps_by_symbol:
        avg_fee = sum(diag.fee_bps_by_symbol.values()) / len(diag.fee_bps_by_symbol)
        lines.append(
            f"  Costo por pata: {diag.fee_bps_by_symbol} (prom. {avg_fee:.1f} bps → "
            f"break-even 2 patas ≈ {2 * avg_fee:.1f} bps, 4 patas ≈ {4 * avg_fee:.1f} bps)"
        )
    if diag.median_fx > 0:
        lines.append(f"  FX mediano:    {diag.median_fx:,.2f} | desvíos (bps): {diag.deviations_bps}")
    return "\n".join(lines)
