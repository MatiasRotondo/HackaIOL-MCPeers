from __future__ import annotations

import json
import os
from contextlib import AsyncExitStack
from typing import Any

from mcp import Client, types


class Upstream:
    def __init__(self, target: str | None = None) -> None:
        self.target = target or os.environ.get("IOL_TARGET", "mock")
        self.stack = AsyncExitStack()
        self.client: Client | None = None

    def describe(self) -> str:
        url = os.environ.get("IOL_MOCK_URL")
        return f"mock ({url})" if self.target == "mock" and url else "mock (en proceso)" if self.target == "mock" else self.target

    async def start(self) -> None:
        if self.target != "mock":
            raise RuntimeError(f"IOL_TARGET={self.target} todavía no está soportado: usá mock")
        url = os.environ.get("IOL_MOCK_URL")
        if url:
            source: Any = url
        else:
            from mcpeers.mock.server import build

            source = build()
        self.client = await self.stack.enter_async_context(
            Client(source, client_info=types.Implementation(name="iol-gateway", version="0.1.0")))

    async def stop(self) -> None:
        await self.stack.aclose()

    async def tools(self) -> list[types.Tool]:
        assert self.client is not None
        return list((await self.client.list_tools()).tools)

    async def call(self, name: str, args: dict[str, Any]) -> types.CallToolResult:
        assert self.client is not None
        return await self.client.call_tool(name, args)

    async def call_json(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        result = await self.call(name, args)
        text = " ".join(c.text for c in result.content if c.type == "text")
        if result.is_error:
            raise RuntimeError(text)
        return result.structured_content or json.loads(text)
