from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class AssetPair:
    ars_symbol: str
    usd_symbol: str
    market_id: str = "BCBA"
    settlement_term: str = "T1"
    min_lot: int = 1


DEFAULT_PAIRS: tuple[AssetPair, ...] = (
    AssetPair("AL30", "AL30D"),
    AssetPair("GD30", "GD30D"),
    AssetPair("SPY", "SPYD"),
    AssetPair("IBIT", "IBITD"),
)


@dataclass(frozen=True)
class BookLevel:
    price: float
    quantity: float


@dataclass(frozen=True)
class OrderBook:
    symbol: str
    bids: tuple[BookLevel, ...]
    asks: tuple[BookLevel, ...]
    source: Literal["depth", "quote"]
    lot_size: int = 1

    @property
    def best_bid(self) -> float | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> float | None:
        return self.asks[0].price if self.asks else None

    @property
    def unit_bid(self) -> float | None:
        return self.best_bid / self.lot_size if self.best_bid else None

    @property
    def unit_ask(self) -> float | None:
        return self.best_ask / self.lot_size if self.best_ask else None


@dataclass(frozen=True)
class PairSnapshot:
    pair: AssetPair
    ars_book: OrderBook
    usd_book: OrderBook
    buy_usd_fx: float
    sell_usd_fx: float


@dataclass(frozen=True)
class OrderLeg:
    symbol: str
    side: Literal["buy", "sell"]
    quantity: int
    limit_price: float
    currency: Literal["ARS", "USD"]
    market_id: str = "BCBA"
    settlement_term: str = "T1"
    expected_fees: float = 0.0
    expected_net: float = 0.0


@dataclass(frozen=True)
class ArbOpportunity:
    mode: Literal["cycle_4leg", "cycle_4leg_usd", "inventory_2leg", "relval_ars"]
    buy_pair: AssetPair
    sell_pair: AssetPair
    buy_usd_fx: float
    sell_usd_fx: float
    gross_spread_bps: float
    net_spread_bps: float
    expected_profit_ars: float
    capital_ars: float
    legs: tuple[OrderLeg, ...]
    reason: str = ""


@dataclass(frozen=True)
class LegResult:
    leg: OrderLeg
    order_id: str | None
    status: Literal["dry_run", "completed", "pending", "cancelled", "failed"]
    executed_quantity: float = 0.0
    executed_price: float | None = None
    error: str | None = None


@dataclass(frozen=True)
class ExecutionReport:
    opportunity: ArbOpportunity
    dry_run: bool
    success: bool
    legs: tuple[LegResult, ...]
    cancelled_orders: tuple[str, ...] = ()
    residual_exposure: dict[str, float] = field(default_factory=dict)
    realized_profit_ars: float | None = None
    error: str | None = None


@dataclass(frozen=True)
class ArbConfig:
    pairs: tuple[AssetPair, ...] = DEFAULT_PAIRS
    mode: Literal["cycle", "inventory", "auto"] = "auto"
    enable_layer2: bool = True
    min_net_spread_bps: float = 15.0
    max_notional_ars: float = 250_000.0
    max_slippage_bps: float = 10.0
    poll_interval_s: float = 1.0
    dry_run: bool = True
    max_cycles: int | None = None
    max_consecutive_errors: int = 3
    min_cash_ars_floor: float = 50_000.0
    min_cash_usd_floor: float = 0.0
    settlement_term: str = "T1"
    fill_timeout_s: float = 2.0
    fill_poll_s: float = 0.25
    fallback_quote_qty: float = 100.0
    relval_entry_bps: float = 120.0
    relval_exit_bps: float = 25.0
    relval_take_profit_bps: float = 180.0
    relval_stop_loss_bps: float = 150.0
    relval_max_position_ars: float = 200_000.0
    relval_max_total_ars: float = 600_000.0
