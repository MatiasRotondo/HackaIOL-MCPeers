from __future__ import annotations

import argparse
import logging
import os
import sys

import json

import anyio
import httpx
from mcp import Client

from mcpeers.iol.api import IOLApi, cash_available, estimate_totals
from mcpeers.iol.client import IOLClient, OperationBlocked, connect


def raw(data: object, limit: int = 600) -> str:
    text = json.dumps(data, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


async def probe_mcp(c: IOLClient) -> None:
    tools = sorted(await c.tools(), key=lambda t: t.name)
    print(f"✅ MCP ({c.target} → {c.kind}): {len(tools)} tools: {', '.join(t.name for t in tools)}")
    if c.kind != "mock":
        for t in tools:
            print(f"   {t.name}({', '.join((t.input_schema or {}).get('properties', {}))})")
        print(f"✅ MCP get_asset_quote SPY: {raw(await c.get_asset_quote('SPY'))}")
        return
    quote = await c.get_asset_quote("SPY")
    print(f"✅ MCP get_asset_quote SPY: {quote['trade']['lot_price']['value']:,.2f} {quote['trade']['lot_price']['currency']}")
    check = await c.validate_order("SPY", "buy", 1)
    check = check.get("result", check)
    print(f"✅ MCP validate_order 1 SPY: {check['status']} (validation_id {check['validation_id'][:8]}…)")


async def probe_api(api: IOLApi, mcp: IOLClient | None) -> None:
    print(f"✅ API ({api.target} → {api.kind}) {api.base_url}/health: {raw(await api.health())}")
    quote = await api.quote("GGAL")
    if api.kind == "sandbox":
        print(f"✅ API quote GGAL: {raw(quote)}")
        print(f"✅ API balances AR: {raw(await api.balances('AR'))}")
        print(f"✅ API positions AR: {raw(await api.positions('AR'))}")
        return
    print(f"✅ API quote GGAL: {quote['prices']['current']}")
    if api.is_real:
        try:
            await api.create_order(api.order_body("GGAL", "buy", quantity=1, limit_price=1))
            print("❌ El guard dejó pasar una orden contra la API real")
        except OperationBlocked as e:
            print(f"✅ Guard: orden real bloqueada ({e})")
        return
    balances = await api.balances("AR")
    print(f"✅ API balances AR: ARS {cash_available(balances, 'ARS'):,.2f} y USD {cash_available(balances, 'USD'):,.2f} "
          "[ILUSTRATIVO]")
    body = api.order_body("GGAL", "buy", quantity=2, limit_price=7300)
    est = estimate_totals(await api.estimate_order(body), "buy")
    print(f"✅ API estimate 2 GGAL @ 7300: neto {est['net_amount']:,.2f}, costos {est['total_fees']:,.2f}")
    order = await api.create_order(body)
    print(f"✅ API create_order: {order['order_id']} ({order['messages'][0]})")
    resting = await api.create_order(api.order_body("GGAL", "buy", quantity=1, limit_price=6000))
    cancelled = await api.cancel_order(resting["order_id"])
    print(f"✅ API orden limit pendiente {resting['order_id']} → {cancelled['status']}")
    today = os.environ.get("MOCK_TODAY", "2026-12-11")
    ops = await api.operations(today, today)
    print(f"✅ API operations: {[(o['order_id'], o['status']) for o in ops]}")
    if mcp:
        status = await mcp.get_order_status(order["order_id"])
        print(f"✅ Cuenta compartida: el MCP ve la orden {order['order_id']} como {status['estado']!r}")


async def run(target: str) -> None:
    if target == "mock":
        from mcpeers.mock.server import build
        server = build()
        transport = httpx.ASGITransport(app=server.streamable_http_app())
        async with Client(server) as session:
            c = IOLClient(session, "mock", "mock")
            await probe_mcp(c)
            async with IOLApi("mock", base_url="http://127.0.0.1/api", transport=transport) as api:
                await probe_api(api, c)
        return
    if target == "real" and os.environ.get("IOL_PROBE_MCP") == "1":
        async with connect("real") as c:
            await probe_mcp(c)
    elif target in ("mock-http", "sandbox") and (target == "mock-http" or os.environ.get("IOL_MCP_URL")):
        async with connect(target) as c:
            await probe_mcp(c)
    async with IOLApi(target) as api:
        await probe_api(api, None)


def main(argv: list[str]) -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)
    ap = argparse.ArgumentParser(prog="iol-probe")
    ap.add_argument("target", nargs="?", default=os.environ.get("IOL_TARGET", "mock"),
                    choices=["mock", "mock-http", "sandbox", "real"])
    a = ap.parse_args(argv)
    try:
        anyio.run(run, a.target)
    except Exception as e:
        print(f"❌ {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
