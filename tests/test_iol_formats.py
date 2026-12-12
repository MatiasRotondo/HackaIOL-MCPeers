from __future__ import annotations

import unittest

from mcpeers.arbitrage.book import parse_depth
from mcpeers.arbitrage.scanner import _limit_price
from mcpeers.iol.api import cash_available, estimate_totals

BALANCES_AR = {
    "ars": {"currency": "ARS", "totals": {"t0": 1000, "t1": 0, "t2": 0, "t3": 0},
            "available": {"t0": 1000, "t1": 0, "t2": 0, "t3": 0},
            "committed": {"t0": 0, "t1": 0, "t2": 0, "t3": 0}, "available_for_withdrawal": 1000},
    "usd": {"currency": "USD", "totals": {"t0": 10, "t1": 0, "t2": 0, "t3": 0},
            "available": {"t0": 10, "t1": 0, "t2": 0, "t3": 0},
            "committed": {"t0": 0, "t1": 0, "t2": 0, "t3": 0}, "available_for_withdrawal": 10},
}

ESTIMATE_AL30D = {
    "amount": {"currency": "USD", "value": 51.32},
    "commission": {"currency": "USD", "value": 0.26},
    "regulatory_fees": {"vat": {"currency": "USD", "value": 0}, "market_fee": {"currency": "ARS", "value": 0}},
}

DEPTH_AL30 = {
    "symbol": "AL30", "market": "BCBA", "settlement_term": "T1", "lot_size": 100,
    "bids": [{"price": 83965.71, "size": 7100, "position": 1}, {"price": 83881.66, "size": 6400, "position": 2}],
    "asks": [{"price": 84133.8, "size": 5400, "position": 1}, {"price": 84217.85, "size": 10600, "position": 2}],
}


class TestRealFormats(unittest.TestCase):
    def test_cash_available_reads_t0_per_currency(self) -> None:
        self.assertEqual(cash_available(BALANCES_AR, "ARS"), 1000.0)
        self.assertEqual(cash_available(BALANCES_AR, "USD"), 10.0)
        self.assertEqual(cash_available({"usd": BALANCES_AR["usd"]}, "ARS"), 0.0)

    def test_estimate_totals_buy_and_sell(self) -> None:
        buy = estimate_totals(ESTIMATE_AL30D, "buy")
        sell = estimate_totals(ESTIMATE_AL30D, "sell")
        self.assertEqual((buy["gross_amount"], buy["total_fees"], buy["net_amount"]), (51.32, 0.26, 51.58))
        self.assertEqual(sell["net_amount"], 51.06)

    def test_estimate_totals_rejects_nonzero_fee_in_other_currency(self) -> None:
        bad = {**ESTIMATE_AL30D, "regulatory_fees": {"market_fee": {"currency": "ARS", "value": 5}}}
        with self.assertRaises(ValueError):
            estimate_totals(bad, "buy")

    def test_estimate_totals_rejects_unknown_format(self) -> None:
        with self.assertRaises(ValueError):
            estimate_totals({"total_fees": 1, "net_amount": 2}, "buy")

    def test_depth_keeps_lot_size_and_unit_price(self) -> None:
        book = parse_depth("AL30", DEPTH_AL30)
        assert book is not None
        self.assertEqual(book.lot_size, 100)
        self.assertEqual(book.bids[0].quantity, 7100)
        self.assertAlmostEqual(book.unit_ask, 841.338)

    def test_limit_price_has_two_decimals_and_stays_within_slippage(self) -> None:
        buy = _limit_price(51.23, "buy", 10.0)
        sell = _limit_price(51.23, "sell", 10.0)
        self.assertEqual((buy, sell), (51.28, 51.18))
        self.assertLessEqual(buy, 51.23 * 1.001)
        self.assertGreaterEqual(sell, 51.23 * 0.999)
        self.assertEqual(_limit_price(84299.56, "buy", 10.0), 84383.85)


if __name__ == "__main__":
    unittest.main()
