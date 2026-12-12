from __future__ import annotations

import unittest

import anyio
import httpx

from mcpeers.arbitrage import (
    ArbConfig,
    AssetPair,
    BookLevel,
    OrderBook,
    diagnose_simulator,
    execute_opportunity,
    fetch_account_state,
    find_opportunities,
    find_relval_opportunities,
    run_once,
    scan_snapshots,
)
from mcpeers.arbitrage.book import parse_depth, parse_quote, vwap_for_quantity
from mcpeers.iol.api import IOLApi
from mcpeers.iol.client import OperationBlocked
from mcpeers.mock import market
from mcpeers.mock.server import build


class TestBook(unittest.TestCase):
    def test_parse_depth_and_vwap(self) -> None:
        raw = {
            "bids": [{"price": 100.0, "quantity": 5}, {"price": 102.0, "quantity": 3}],
            "asks": [{"price": 105.0, "quantity": 4}, {"price": 103.0, "quantity": 2}],
        }
        book = parse_depth("AL30", raw)
        assert book is not None
        self.assertEqual(book.source, "depth")
        self.assertEqual(book.best_bid, 102.0)
        self.assertEqual(book.best_ask, 103.0)
        vwap, worst = vwap_for_quantity(book.asks, 5)
        self.assertAlmostEqual(vwap, (2 * 103.0 + 3 * 105.0) / 5.0)
        self.assertEqual(worst, 105.0)
        self.assertIsNone(vwap_for_quantity(book.asks, 10))

    def test_parse_quote_fallback(self) -> None:
        raw = {"prices": {"current": 50.0, "bid": 49.5, "ask": 50.5}}
        book = parse_quote("SPY", raw, fallback_qty=25.0)
        assert book is not None
        self.assertEqual(book.source, "quote")
        self.assertEqual(book.best_bid, 49.5)
        self.assertEqual(book.best_ask, 50.5)
        self.assertEqual(book.asks[0].quantity, 25.0)


class TestArbitrageEndToEnd(unittest.TestCase):
    def _make_api(self, account: market.Account) -> IOLApi:
        server = build(account=account)
        transport = httpx.ASGITransport(app=server.streamable_http_app())
        return IOLApi("mock", base_url="http://127.0.0.1/api", transport=transport)

    def test_no_opportunity_when_spread_below_fees(self) -> None:
        async def scenario() -> None:
            account = market.Account()
            config = ArbConfig(enable_layer2=False, min_net_spread_bps=15.0, dry_run=True)
            async with self._make_api(account) as api:
                summary = await run_once(api, config)
            self.assertEqual(len(summary.snapshots), 4)
            self.assertEqual(summary.opportunities, ())
            self.assertIsNone(summary.report)

        anyio.run(scenario)

    def test_cycle_4leg_executes_and_generates_profit(self) -> None:
        async def scenario() -> None:
            account = market.Account(
                cash={"ARS": 1_250_000.0, "USD": 0.0},
                holdings={},
                fungible=True,
                commission_rate=0.001,
                market_fee_rate=0.0005,
                price_overrides={"AL30": 95_000.0, "AL30D": 66.5, "IBIT": 7_900.0, "IBITD": 5.12},
            )
            config = ArbConfig(mode="cycle", min_net_spread_bps=25.0, max_notional_ars=250_000.0, dry_run=False)
            before_ars = account.cash["ARS"]
            async with self._make_api(account) as api:
                summary = await run_once(api, config)
            self.assertTrue(summary.opportunities)
            self.assertIsNotNone(summary.report)
            assert summary.report is not None
            self.assertTrue(summary.report.success)
            self.assertEqual(len(summary.report.legs), 4)
            self.assertEqual(summary.report.residual_exposure, {})
            self.assertGreater(account.cash["ARS"], before_ars)
            self.assertEqual(account.holdings, {})

        anyio.run(scenario)

    def test_inventory_2leg_works_without_fungibility(self) -> None:
        async def scenario() -> None:
            account = market.Account(
                cash={"ARS": 500_000.0, "USD": 0.0},
                holdings={"AL30D": {"cantidad": 500, "ppc": 66.0}},
                fungible=False,
                commission_rate=0.001,
                market_fee_rate=0.0005,
                price_overrides={"AL30": 95_000.0, "AL30D": 66.5, "IBIT": 7_900.0, "IBITD": 5.12},
            )
            config = ArbConfig(mode="inventory", min_net_spread_bps=25.0, max_notional_ars=250_000.0, dry_run=False)
            async with self._make_api(account) as api:
                summary = await run_once(api, config)
            self.assertTrue(summary.opportunities)
            opp = summary.opportunities[0]
            self.assertEqual(opp.mode, "inventory_2leg")
            self.assertEqual(len(opp.legs), 2)
            assert summary.report is not None
            self.assertTrue(summary.report.success)
            self.assertGreater(account.cash["USD"], 0.0)
            self.assertEqual(account.holdings.get("AL30", {}).get("cantidad"), 200)
            self.assertEqual(account.holdings.get("AL30D", {}).get("cantidad"), 300)

        anyio.run(scenario)

    def test_dry_run_does_not_mutate_account(self) -> None:
        async def scenario() -> None:
            account = market.Account(
                cash={"ARS": 1_250_000.0, "USD": 0.0},
                holdings={},
                fungible=True,
                commission_rate=0.001,
                market_fee_rate=0.0005,
                price_overrides={"AL30": 95_000.0, "AL30D": 66.5, "IBIT": 7_900.0, "IBITD": 5.12},
            )
            config = ArbConfig(mode="cycle", min_net_spread_bps=25.0, dry_run=True)
            async with self._make_api(account) as api:
                summary = await run_once(api, config)
            assert summary.report is not None
            self.assertTrue(summary.report.dry_run)
            self.assertEqual(account.cash["ARS"], 1_250_000.0)
            self.assertEqual(account.orders, {})

        anyio.run(scenario)

    def test_failed_leg_aborts_and_reports_residual(self) -> None:
        async def scenario() -> None:
            account = market.Account(
                cash={"ARS": 1_250_000.0, "USD": 0.0},
                holdings={},
                fungible=False,
                commission_rate=0.001,
                market_fee_rate=0.0005,
                price_overrides={"AL30": 95_000.0, "AL30D": 66.5, "IBIT": 7_900.0, "IBITD": 5.12},
            )
            config = ArbConfig(mode="cycle", min_net_spread_bps=25.0, dry_run=False)
            async with self._make_api(account) as api:
                state = await fetch_account_state(api)
                snaps = await scan_snapshots(api, config.pairs)
                opps = await find_opportunities(api, config, snaps, state)
                self.assertTrue(opps)
                report = await execute_opportunity(api, opps[0], config)
            self.assertFalse(report.success)
            self.assertEqual(len(report.legs), 2)
            self.assertEqual(report.legs[0].status, "completed")
            self.assertEqual(report.legs[1].status, "failed")
            self.assertIn("AL30", report.residual_exposure)

        anyio.run(scenario)

    def test_real_target_blocked_by_guard(self) -> None:
        api = IOLApi("real", username="x", password="y")
        with self.assertRaises(OperationBlocked):
            api.authorize("create_order", human_approved=False)

    def test_cycle_4leg_usd_starts_from_usd_cash(self) -> None:
        async def scenario() -> None:
            account = market.Account(
                cash={"ARS": 0.0, "USD": 200.0},
                holdings={},
                fungible=True,
                commission_rate=0.001,
                market_fee_rate=0.0005,
                price_overrides={"AL30": 95_000.0, "AL30D": 66.5, "IBIT": 7_900.0, "IBITD": 5.12},
            )
            config = ArbConfig(
                mode="cycle",
                enable_layer2=False,
                min_net_spread_bps=25.0,
                max_notional_ars=300_000.0,
                dry_run=False,
            )
            async with self._make_api(account) as api:
                summary = await run_once(api, config)
            self.assertTrue(summary.opportunities)
            self.assertEqual(summary.opportunities[0].mode, "cycle_4leg_usd")
            assert summary.report is not None
            self.assertTrue(summary.report.success)
            self.assertEqual(summary.report.residual_exposure, {})
            self.assertGreater(account.cash["USD"], 200.0)

        anyio.run(scenario)

    def test_layer2_relval_entry_and_mean_reversion_exit_in_ars(self) -> None:
        async def scenario() -> None:
            account = market.Account(
                cash={"ARS": 500_000.0, "USD": 0.0},
                holdings={},
                fungible=False,
                commission_rate=0.001,
                market_fee_rate=0.0005,
                price_overrides={"IBIT": 7_100.0, "IBITD": 5.12},
            )
            config = ArbConfig(
                mode="inventory",
                enable_layer2=True,
                min_net_spread_bps=15.0,
                relval_entry_bps=100.0,
                relval_exit_bps=25.0,
                dry_run=False,
            )
            async with self._make_api(account) as api:
                entry = await run_once(api, config)
                self.assertTrue(entry.opportunities)
                self.assertEqual(entry.opportunities[0].mode, "relval_ars")
                self.assertEqual(entry.opportunities[0].reason, "entry_cheap_fx")
                assert entry.report is not None and entry.report.success
                self.assertGreater(account.holdings.get("IBIT", {}).get("cantidad", 0), 0)

                account.price_overrides["IBIT"] = 7_580.0
                exit_tick = await run_once(api, config)
                self.assertTrue(exit_tick.opportunities)
                self.assertEqual(exit_tick.opportunities[0].mode, "relval_ars")
                self.assertIn(exit_tick.opportunities[0].reason, ("mean_reversion", "take_profit"))
                assert exit_tick.report is not None and exit_tick.report.success
                self.assertNotIn("IBIT", account.holdings)
                self.assertGreater(account.cash["ARS"], 500_000.0)

        anyio.run(scenario)

    def test_layer2_stop_loss_triggers(self) -> None:
        async def scenario() -> None:
            account = market.Account(
                cash={"ARS": 500_000.0, "USD": 0.0},
                holdings={"IBIT": {"cantidad": 10, "ppc": 7_580.0}},
                fungible=False,
                commission_rate=0.001,
                market_fee_rate=0.0005,
                price_overrides={"IBIT": 7_200.0, "IBITD": 5.12},
            )
            config = ArbConfig(
                mode="inventory",
                enable_layer2=True,
                relval_stop_loss_bps=150.0,
                dry_run=False,
            )
            async with self._make_api(account) as api:
                state = await fetch_account_state(api)
                snaps = await scan_snapshots(api, config.pairs)
                opps = await find_relval_opportunities(api, config, snaps, state)
                self.assertTrue(opps)
                self.assertEqual(opps[0].reason, "stop_loss")

        anyio.run(scenario)

    def test_simulator_diagnostic_probe(self) -> None:
        async def scenario() -> None:
            account = market.Account()
            config = ArbConfig()
            async with self._make_api(account) as api:
                diag = await diagnose_simulator(api, config.pairs)
            self.assertTrue(diag.depth_supported)
            self.assertEqual(len(diag.active_pairs), 4)
            self.assertIn("AL30", diag.fee_bps_by_symbol)
            self.assertGreater(diag.median_fx, 0.0)

        anyio.run(scenario)


if __name__ == "__main__":
    unittest.main()
