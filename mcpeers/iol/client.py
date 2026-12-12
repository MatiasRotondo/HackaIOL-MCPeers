from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from mcpeers.guard.policy import decide
from mcpeers.iol import oauth
from mcpeers.iol.targets import SERVER_NAME, declared, resolve


class OperationBlocked(PermissionError):
    pass


class IOLToolError(RuntimeError):
    def __init__(self, tool: str, message: str) -> None:
        super().__init__(f"{tool}: {message}")
        self.tool = tool
        self.message = message


def _parse(tool: str, result: Any) -> Any:
    text = "\n".join(c.text for c in result.content if getattr(c, "type", None) == "text")
    if result.is_error:
        raise IOLToolError(tool, text or "error sin detalle")
    if result.structured_content is not None:
        sc = result.structured_content
        return sc["result"] if set(sc) == {"result"} else sc
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text


class IOLClient:
    def __init__(self, session: Client, target: str, kind: str) -> None:
        self.session = session
        self.target = target
        self.kind = kind

    @property
    def is_real(self) -> bool:
        return self.kind == "real"

    def authorize(self, tool: str, human_approved: bool = False) -> None:
        verdict = decide(f"mcp__{SERVER_NAME[self.kind]}__{tool}")
        if verdict.decision == "allow":
            return
        if verdict.decision == "ask" and human_approved:
            return
        raise OperationBlocked(verdict.reason)

    async def tools(self) -> list[Any]:
        return list((await self.session.list_tools()).tools)

    async def call(self, tool: str, arguments: dict[str, Any] | None = None, *, human_approved: bool = False) -> Any:
        try:
            self.authorize(tool, human_approved)
        except OperationBlocked:
            raise
        except Exception as exc:
            raise OperationBlocked(f"error evaluando la policy de {tool}: {exc}") from exc
        args = {k: v for k, v in (arguments or {}).items() if v is not None}
        return _parse(tool, await self.session.call_tool(tool, args))

    async def get_balance(self) -> Any:
        return await self.call("get_balance")

    async def get_portfolio(self) -> Any:
        return await self.call("get_portfolio")

    async def get_asset_quote(self, symbol: str) -> Any:
        return await self.call("get_asset_quote", {"symbol": symbol})

    async def get_asset_info(self, symbol: str) -> Any:
        return await self.call("get_asset_info", {"symbol": symbol})

    async def get_price_history(self, symbol: str, from_date: str, to_date: str) -> Any:
        return await self.call("get_price_history", {"symbol": symbol, "from_date": from_date, "to_date": to_date})

    async def validate_order(self, symbol: str, side: str, quantity: float, price: float | None = None) -> Any:
        return await self.call("validate_order", {"symbol": symbol, "side": side, "quantity": quantity, "price": price})

    async def place_order(self, symbol: str, side: str, quantity: float, price: float | None = None, *,
                          human_approved: bool = False) -> Any:
        return await self.call("place_order", {"symbol": symbol, "side": side, "quantity": quantity, "price": price},
                               human_approved=human_approved)

    async def get_order_status(self, order_id: str) -> Any:
        return await self.call("get_order_status", {"order_id": order_id})


def _session(target: str) -> tuple[Client, str]:
    if target == "mock":
        from mcpeers.mock.server import build
        return Client(build()), "mock"
    endpoint = resolve(target, "mcp")
    if endpoint.kind == "mock":
        return Client(endpoint.url), "mock"
    http = create_mcp_http_client(auth=oauth.provider(endpoint.url))
    return Client(streamable_http_client(endpoint.url, http_client=http)), endpoint.kind


@asynccontextmanager
async def connect(target: str | None = None) -> AsyncIterator[IOLClient]:
    name = declared(target)
    session, kind = _session(name)
    async with session:
        yield IOLClient(session, name, kind)
