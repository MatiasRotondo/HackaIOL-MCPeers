from __future__ import annotations

import logging
from dataclasses import dataclass

import anyio

from mcpeers.arbitrage.executor import execute_opportunity
from mcpeers.arbitrage.models import ArbConfig, ArbOpportunity, ExecutionReport, PairSnapshot
from mcpeers.arbitrage.relval import find_relval_opportunities
from mcpeers.arbitrage.scanner import AccountState, fetch_account_state, find_opportunities, scan_snapshots
from mcpeers.iol.api import IOLApi

log = logging.getLogger("mcpeers.arbitrage.runner")


@dataclass(frozen=True)
class TickSummary:
    cycle: int
    account: AccountState
    snapshots: tuple[PairSnapshot, ...]
    opportunities: tuple[ArbOpportunity, ...]
    report: ExecutionReport | None


async def run_once(api: IOLApi, config: ArbConfig, *, cycle: int = 1) -> TickSummary:
    account = await fetch_account_state(api)
    snapshots = await scan_snapshots(api, config.pairs, fallback_qty=config.fallback_quote_qty)
    opportunities = await find_opportunities(api, config, snapshots, account)
    if not opportunities and config.enable_layer2:
        opportunities = await find_relval_opportunities(api, config, snapshots, account)
    report: ExecutionReport | None = None
    if opportunities:
        report = await execute_opportunity(api, opportunities[0], config)
    return TickSummary(
        cycle=cycle,
        account=account,
        snapshots=tuple(snapshots),
        opportunities=tuple(opportunities),
        report=report,
    )


async def run_loop(api: IOLApi, config: ArbConfig, *, on_tick=None) -> list[TickSummary]:
    summaries: list[TickSummary] = []
    consecutive_errors = 0
    cycle = 0
    while config.max_cycles is None or cycle < config.max_cycles:
        cycle += 1
        try:
            summary = await run_once(api, config, cycle=cycle)
            consecutive_errors = 0
            summaries.append(summary)
            if on_tick is not None:
                on_tick(summary)
            if summary.report and not summary.report.success:
                consecutive_errors += 1
        except Exception as exc:
            consecutive_errors += 1
            log.exception("cycle %d failed (%d/%d): %s", cycle, consecutive_errors, config.max_consecutive_errors, exc)
        if consecutive_errors >= config.max_consecutive_errors:
            log.error("circuit breaker triggered after %d consecutive errors", consecutive_errors)
            break
        if config.max_cycles is not None and cycle >= config.max_cycles:
            break
        await anyio.sleep(config.poll_interval_s)
    return summaries
