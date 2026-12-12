from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

NOT_LINKED_MARKERS = ("🔌", "todavía no está conectada", "no está conectada", "Reconectá")


class NotLinked(RuntimeError):
    pass


class ToolError(RuntimeError):
    def __init__(self, tool: str, message: str) -> None:
        super().__init__(f"{tool}: {message}")
        self.tool = tool


def data_key(tool: str, args: dict[str, Any]) -> str:
    return f"{tool}:{json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(',', ':'))}"


def parse(tool: str, result: Any) -> Any:
    text = "\n".join(c.text for c in result.content if getattr(c, "type", None) == "text")
    if result.is_error:
        if any(marker in text for marker in NOT_LINKED_MARKERS):
            raise NotLinked(text)
        raise ToolError(tool, text or "error sin detalle")
    if result.structured_content is not None:
        sc = result.structured_content
        return sc["result"] if set(sc) == {"result"} else sc
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text


class Remote:
    def __init__(self, url: str, token: str | None = None, name: str = "mcp") -> None:
        self.url = url
        self.token = token
        self.name = name

    @asynccontextmanager
    async def session(self, user: str | None = None) -> AsyncIterator[Client]:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        if user:
            headers["X-Usuario"] = user
        http = create_mcp_http_client(headers=headers or None)
        async with http:
            async with Client(streamable_http_client(self.url, http_client=http)) as client:
                yield client

    async def call(self, tool: str, args: dict[str, Any] | None = None, *, retries: int = 0,
                   wait: float = 5.0, user: str | None = None) -> Any:
        body = {k: v for k, v in (args or {}).items() if v is not None}
        attempt = 0
        while True:
            try:
                async with self.session(user) as client:
                    return parse(tool, await client.call_tool(tool, body))
            except NotLinked:
                if attempt >= retries:
                    raise
                attempt += 1
                await asyncio.sleep(wait)


def gateway() -> Remote:
    return Remote(os.environ.get("GATEWAY_URL", "http://127.0.0.1:8766/mcp"),
                  os.environ.get("GATEWAY_AGENT_TOKEN"), "gateway")


def inversiones() -> Remote:
    return Remote(os.environ.get("INVERSIONES_URL", "http://127.0.0.1:8769/mcp"), None, "inversiones")
