from __future__ import annotations

import json
import os
from typing import Any, AsyncGenerator

import anyio
import httpx2
from mcp import Client, types
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from mcpeers.gateway import iol_link, state
from mcpeers.iol.targets import declared, resolve

INFO = types.Implementation(name="iol-gateway", version="0.1.0")


class IOLBearer(httpx2.Auth):
    def __init__(self, username: str | None) -> None:
        self.username = username

    async def async_auth_flow(self, request: httpx2.Request) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        request.headers["Authorization"] = f"Bearer {await iol_link.access_token(self.username)}"
        response = yield request
        if response.status_code == 401:
            request.headers["Authorization"] = f"Bearer {await iol_link.access_token(self.username, force_refresh=True)}"
            yield request


class Upstream:
    def __init__(self, target: str | None = None, username: str | None = None) -> None:
        self.username = username
        self.target = declared(target or os.environ.get("IOL_TARGET"))
        self.kind = "mock" if self.target in ("mock", "mock-http") else resolve(self.target, "mcp").kind
        self.client: Client | None = None
        self.error: Exception | None = None
        self.lock = anyio.Lock()
        self._need = anyio.Event()
        self._ready = anyio.Event()
        self._drop = anyio.Event()
        self._closed = anyio.Event()
        self._running = False

    @property
    def is_live(self) -> bool:
        return self.kind in ("sandbox", "real")

    def describe(self) -> str:
        if self.target == "mock":
            return "mock (en proceso)"
        return f"{self.kind} ({resolve(self.target, 'mcp').url})"

    def _session(self) -> Client:
        if self.target == "mock":
            from mcpeers.mock.server import build

            return Client(build(), client_info=INFO)
        if not self.is_live:
            return Client(resolve(self.target, "mcp").url, client_info=INFO)
        http = create_mcp_http_client(auth=IOLBearer(self.username))
        return Client(streamable_http_client(resolve(self.target, "mcp").url, http_client=http), client_info=INFO)

    async def run(self) -> None:
        self._running = True
        try:
            while True:
                await self._need.wait()
                self._need = anyio.Event()
                try:
                    async with self._session() as client:
                        self.client = client
                        self._ready.set()
                        await self._drop.wait()
                except Exception as exc:
                    self.error = exc
                self.client = None
                self._drop = anyio.Event()
                self._ready.set()
                self._closed.set()
        finally:
            self._running = False
            self.client = None

    async def start(self) -> None:
        if not self.is_live:
            await self._connect()

    async def stop(self) -> None:
        self._drop.set()

    async def _connect(self) -> Client:
        async with self.lock:
            if self.client is not None:
                return self.client
            if not self._running:
                await anyio.sleep(0)
            if not self._running:
                raise RuntimeError("La conexión con IOL no está iniciada.")
            if self.is_live and not iol_link.linked(self.username):
                raise iol_link.NotLinked("La cuenta de IOL todavía no está conectada al Gateway.")
            self.error = None
            self._ready = anyio.Event()
            self._need.set()
            await self._ready.wait()
            if self.client is None:
                raise self.error or RuntimeError("No se pudo conectar con IOL.")
            return self.client

    async def _reset(self) -> None:
        async with self.lock:
            if self.client is None:
                return
            self._closed = anyio.Event()
            self._drop.set()
            with anyio.move_on_after(5):
                await self._closed.wait()

    async def tools(self) -> list[types.Tool]:
        client = await self._connect()
        try:
            return list((await client.list_tools()).tools)
        except iol_link.NotLinked:
            raise
        except Exception:
            await self._reset()
            return list((await (await self._connect()).list_tools()).tools)

    async def call(self, name: str, args: dict[str, Any]) -> types.CallToolResult:
        client = await self._connect()
        try:
            return await client.call_tool(name, args)
        except iol_link.NotLinked:
            raise
        except Exception:
            await self._reset()
            raise

    async def resources(self) -> list[types.Resource]:
        try:
            return list((await (await self._connect()).list_resources()).resources)
        except iol_link.NotLinked:
            raise
        except Exception:
            return []

    async def read_resource(self, uri: str) -> types.ReadResourceResult:
        return await (await self._connect()).read_resource(uri)

    async def call_json(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        result = await self.call(name, args)
        text = " ".join(c.text for c in result.content if c.type == "text")
        if result.is_error:
            raise RuntimeError(text)
        return result.structured_content or json.loads(text)


class Pool:
    def __init__(self, shared: Upstream | None = None) -> None:
        self.template = shared or Upstream()
        self.target = self.template.target
        self.kind = self.template.kind
        self.is_live = self.template.is_live
        self.shared = None if self.is_live else self.template
        self.users: dict[str, Upstream] = {}
        self.tg: Any = None

    def describe(self) -> str:
        return self.template.describe()

    async def start(self, tg: Any) -> None:
        self.tg = tg
        if self.shared:
            tg.start_soon(self.shared.run)
            await anyio.sleep(0)
            await self.shared.start()

    async def stop(self) -> None:
        for up in [self.shared, *self.users.values()]:
            if up:
                await up.stop()

    def current(self) -> Upstream:
        if self.shared:
            return self.shared
        username = state.CURRENT_USER.get()
        if not username:
            raise iol_link.NotLinked("No sé a qué usuario corresponde este pedido: conectá el conector con tu usuario.")
        up = self.users.get(username)
        if up is None:
            if self.tg is None:
                raise RuntimeError("El Gateway todavía no arrancó.")
            up = self.users[username] = Upstream(self.target, username)
            self.tg.start_soon(up.run)
        return up
