from __future__ import annotations

import argparse
import logging
import os
import sys

import anyio
import httpx

from mcpeers.arbitrage.models import DEFAULT_PAIRS, ArbConfig, AssetPair
from mcpeers.arbitrage.probe import diagnose_simulator, format_diagnostic
from mcpeers.arbitrage.runner import TickSummary, run_loop
from mcpeers.iol.api import IOLApi


def _parse_pairs(raw: str | None, term: str) -> tuple[AssetPair, ...]:
    if not raw:
        return tuple(AssetPair(p.ars_symbol, p.usd_symbol, p.market_id, term, p.min_lot) for p in DEFAULT_PAIRS)
    pairs: list[AssetPair] = []
    for item in raw.split(","):
        ars, sep, usd = item.strip().partition(":")
        if not sep or not ars or not usd:
            raise ValueError(f"Par inválido {item!r}: usá formato ARS:USD (ej. AL30:AL30D)")
        pairs.append(AssetPair(ars.upper(), usd.upper(), settlement_term=term))
    return tuple(pairs)


def _print_tick(summary: TickSummary) -> None:
    print(f"\n── Ciclo #{summary.cycle} · Caja ARS {summary.account.cash_ars:,.2f} · USD {summary.account.cash_usd:,.2f}")
    if summary.snapshots:
        print("   Par          TC compra USD    TC venta USD    Fuente")
        for s in summary.snapshots:
            label = f"{s.pair.ars_symbol}/{s.pair.usd_symbol}"
            print(f"   {label:<12} {s.buy_usd_fx:>13,.2f} {s.sell_usd_fx:>15,.2f}    {s.ars_book.source}")
    if not summary.opportunities:
        print("   Sin oportunidades por encima del spread mínimo neto.")
        return
    best = summary.opportunities[0]
    reason_suffix = f" · {best.reason}" if best.reason else ""
    print(
        f"   Oportunidad [{best.mode}{reason_suffix}]: {best.buy_pair.ars_symbol}/{best.buy_pair.usd_symbol} "
        f"(TC {best.buy_usd_fx:,.2f}) → {best.sell_pair.ars_symbol}/{best.sell_pair.usd_symbol} "
        f"(TC {best.sell_usd_fx:,.2f}) | bruto {best.gross_spread_bps:.1f} bps · neto {best.net_spread_bps:.1f} bps "
        f"| ganancia est. ARS {best.expected_profit_ars:,.2f}"
    )
    for leg in best.legs:
        print(
            f"     · {leg.side.upper():<4} {leg.quantity:>4} {leg.symbol:<6} @ {leg.limit_price:>10,.4f} "
            f"{leg.currency} (costos {leg.expected_fees:,.2f}, neto {leg.expected_net:,.2f})"
        )
    if summary.report:
        rep = summary.report
        tag = "DRY-RUN" if rep.dry_run else ("EJECUTADA" if rep.success else "FALLIDA")
        print(f"   Resultado [{tag}]:")
        for lr in rep.legs:
            oid = f" #{lr.order_id}" if lr.order_id else ""
            err = f" ({lr.error})" if lr.error else ""
            print(f"     · {lr.leg.side.upper():<4} {lr.leg.symbol:<6}{oid}: {lr.status}{err}")
        if rep.realized_profit_ars is not None:
            print(f"   Ganancia realizada est.: ARS {rep.realized_profit_ars:,.2f}")
        if rep.residual_exposure:
            print(f"   Exposición residual: {rep.residual_exposure}")


async def _run_demo(config: ArbConfig) -> None:
    from mcpeers.mock import market
    from mcpeers.mock.server import build

    account = market.Account(
        cash={"ARS": 1_250_000.0, "USD": 0.0},
        holdings={},
        fungible=True,
        commission_rate=0.001,
        market_fee_rate=0.0005,
        price_overrides={"AL30": 95_000.0, "AL30D": 66.5, "IBIT": 7_900.0, "IBITD": 5.12},
    )
    server = build(account=account)
    transport = httpx.ASGITransport(app=server.streamable_http_app())
    print("Demo in-process contra mock con descalce [ILUSTRATIVO] entre AL30 e IBIT:")
    async with IOLApi("mock", base_url="http://127.0.0.1/api", transport=transport) as api:
        before_ars = account.cash["ARS"]
        before_usd = account.cash["USD"]
        await run_loop(api, config, on_tick=_print_tick)
        after_ars = account.cash["ARS"]
        after_usd = account.cash["USD"]
        print(
            f"\nSaldo final mock [ILUSTRATIVO]: ARS {before_ars:,.2f} → {after_ars:,.2f} "
            f"(Δ {after_ars - before_ars:+,.2f}) | USD {before_usd:,.2f} → {after_usd:,.2f}"
        )


async def _run_target(target: str, config: ArbConfig, *, probe_only: bool = False) -> None:
    if target == "mock":
        from mcpeers.mock.server import build

        server = build()
        transport = httpx.ASGITransport(app=server.streamable_http_app())
        async with IOLApi("mock", base_url="http://127.0.0.1/api", transport=transport) as api:
            if probe_only:
                print(format_diagnostic(await diagnose_simulator(api, config.pairs)))
                return
            await run_loop(api, config, on_tick=_print_tick)
        return
    async with IOLApi(target) as api:
        if probe_only:
            print(format_diagnostic(await diagnose_simulator(api, config.pairs)))
            return
        await run_loop(api, config, on_tick=_print_tick)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="mcpeers-arbitraje", description="Arbitraje MEP (Capa 1) y valor relativo ARS (Capa 2) sobre API IOL")
    ap.add_argument("--target", default=os.environ.get("IOL_TARGET", "mock-http"),
                    choices=["mock", "mock-http", "sandbox", "real"])
    ap.add_argument("--mode", default="auto", choices=["cycle", "inventory", "auto"])
    ap.add_argument("--no-layer2", action="store_true", help="Desactiva Capa 2 (valor relativo en ARS)")
    ap.add_argument("--pairs", default=None, help="Lista ARS:USD separada por coma (ej. AL30:AL30D,GD30:GD30D)")
    ap.add_argument("--term", default="T1", choices=["T0", "T1", "T2"])
    ap.add_argument("--min-spread-bps", type=float, default=15.0)
    ap.add_argument("--max-notional", type=float, default=250_000.0)
    ap.add_argument("--max-slippage-bps", type=float, default=10.0)
    ap.add_argument("--cash-floor", type=float, default=50_000.0)
    ap.add_argument("--relval-entry-bps", type=float, default=120.0)
    ap.add_argument("--relval-tp-bps", type=float, default=180.0)
    ap.add_argument("--relval-sl-bps", type=float, default=150.0)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--cycles", type=int, default=None)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--probe", action="store_true", help="Diagnóstico de solo lectura del simulador (saldos, fees, depth, T0/T1)")
    ap.add_argument("--execute", action="store_true", help="Ejecuta órdenes reales en el target (por defecto dry-run)")
    ap.add_argument("--demo", action="store_true", help="Corre un escenario autocontenido contra el mock in-process")
    args = ap.parse_args(argv)

    max_cycles = 1 if (args.once or args.demo and args.cycles is None) else args.cycles
    dry_run = not args.execute and not args.demo
    if args.demo and not args.execute:
        dry_run = False

    config = ArbConfig(
        pairs=_parse_pairs(args.pairs, args.term),
        mode=args.mode,
        enable_layer2=not args.no_layer2,
        min_net_spread_bps=args.min_spread_bps,
        max_notional_ars=args.max_notional,
        max_slippage_bps=args.max_slippage_bps,
        poll_interval_s=args.interval,
        dry_run=dry_run,
        max_cycles=max_cycles,
        min_cash_ars_floor=args.cash_floor,
        settlement_term=args.term,
        relval_entry_bps=args.relval_entry_bps,
        relval_take_profit_bps=args.relval_tp_bps,
        relval_stop_loss_bps=args.relval_sl_bps,
    )

    try:
        if args.demo:
            anyio.run(_run_demo, config)
        else:
            anyio.run(lambda: _run_target(args.target, config, probe_only=args.probe))
    except KeyboardInterrupt:
        print("\nDetenido por el usuario.")
    except Exception as exc:
        print(f"❌ {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
