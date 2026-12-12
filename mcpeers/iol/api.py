from __future__ import annotations

import datetime as dt
import os
import time
import uuid
from typing import Any

import anyio
import httpx

from mcpeers.guard.policy import decide
from mcpeers.iol.client import OperationBlocked
from mcpeers.iol.targets import resolve

REFRESH_MARGIN = 60
OPERATIVE = {"create_order": "place_order", "cancel_order": "cancel_order"}


class IOLApiError(RuntimeError):
    def __init__(self, status: int, code: str, message: str, trace_id: str | None, details: Any = None) -> None:
        super().__init__(f"[{status} {code}] {message} (trace {trace_id})")
        self.status, self.code, self.message, self.trace_id, self.details = status, code, message, trace_id, details


def cash_available(balances: Any, currency: str, term: str = "t0") -> float:
    if not isinstance(balances, dict):
        return 0.0
    block = balances.get(currency.lower())
    if not isinstance(block, dict):
        return 0.0
    available = block.get("available")
    if isinstance(available, dict):
        return float(available.get(term.lower()) or 0.0)
    return float(available or 0.0)


def estimate_totals(estimate: Any, side: str) -> dict[str, Any]:
    if not isinstance(estimate, dict) or not isinstance(estimate.get("amount"), dict):
        raise ValueError(f"Estimación con formato desconocido: {estimate!r}")
    currency = estimate["amount"].get("currency")
    gross = float(estimate["amount"].get("value") or 0.0)
    charges = [estimate.get("commission")] + list((estimate.get("regulatory_fees") or {}).values())
    fees = 0.0
    for charge in charges:
        if not isinstance(charge, dict):
            continue
        value = float(charge.get("value") or 0.0)
        if value and charge.get("currency") != currency:
            raise ValueError(f"Costo en {charge.get('currency')} para una orden en {currency}: no se puede sumar")
        fees += value
    net = gross + fees if side.lower() == "buy" else gross - fees
    return {"currency": currency, "gross_amount": round(gross, 2), "total_fees": round(fees, 2),
            "net_amount": round(net, 2)}


class IOLApi:
    def __init__(self, target: str | None = None, *, base_url: str | None = None, username: str | None = None,
                 password: str | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.endpoint = resolve(target, "api", base_url)
        self.target, self.kind, self.base_url = self.endpoint.target, self.endpoint.kind, self.endpoint.url
        fallback = "mock" if self.kind == "mock" else ""
        self._username = username or os.environ.get("IOL_USERNAME") or fallback
        self._password = password or os.environ.get("IOL_PASSWORD") or fallback
        self._http = httpx.AsyncClient(base_url=self.base_url, transport=transport, timeout=20.0)
        self._access: str | None = None
        self._refresh: str | None = None
        self._expires_at = 0.0
        self._lock = anyio.Lock()

    @property
    def is_real(self) -> bool:
        return self.kind == "real"

    async def __aenter__(self) -> IOLApi:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self._http.aclose()

    @staticmethod
    def _unwrap(response: httpx.Response) -> Any:
        trace = response.headers.get("x-iol-trace-id")
        try:
            body = response.json()
        except ValueError:
            raise IOLApiError(response.status_code, "NON_JSON", response.text[:300], trace) from None
        error = body.get("error") if isinstance(body, dict) else None
        if response.is_error or error:
            error = error or {}
            raise IOLApiError(response.status_code, str(error.get("code", "HTTP_ERROR")),
                              str(error.get("message", response.reason_phrase)),
                              trace or (body.get("meta") or {}).get("trace_id"), error.get("details"))
        return body.get("data") if isinstance(body, dict) and "data" in body else body

    async def _token(self, payload: dict[str, Any]) -> None:
        data = self._unwrap(await self._http.post("/auth/token", json=payload))
        self._access = data["access_token"]
        self._refresh = data.get("refresh_token") or self._refresh
        self._expires_at = time.time() + float(data.get("expires_in") or 900)

    async def login(self) -> None:
        if not self._username or not self._password:
            raise PermissionError(f"Faltan IOL_USERNAME / IOL_PASSWORD en el entorno para {self.base_url}")
        await self._token({"grant_type": "password", "username": self._username, "password": self._password})

    async def _ensure_token(self, force: bool = False) -> str:
        async with self._lock:
            if not force and self._access and time.time() < self._expires_at - REFRESH_MARGIN:
                return self._access
            if self._refresh:
                try:
                    await self._token({"grant_type": "refresh_token", "refresh_token": self._refresh})
                    return self._access
                except IOLApiError:
                    self._refresh = None
            await self.login()
            return self._access

    async def request(self, method: str, path: str, *, params: dict[str, Any] | None = None,
                      json: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        json = {k: v for k, v in json.items() if v is not None} if json is not None else None
        for attempt in (0, 1):
            token = await self._ensure_token(force=attempt == 1)
            response = await self._http.request(method, path, params=params, json=json,
                                                headers={**(headers or {}), "Authorization": f"Bearer {token}"})
            if response.status_code != 401 or attempt == 1:
                return self._unwrap(response)

    def authorize(self, action: str, human_approved: bool = False) -> None:
        if action not in OPERATIVE:
            return
        try:
            verdict = decide(f"mcp__{self.endpoint.server_name}__{OPERATIVE[action]}")
        except Exception as exc:
            raise OperationBlocked(f"error evaluando la policy de {action}: {exc}") from exc
        if verdict.decision == "allow" or (verdict.decision == "ask" and human_approved):
            return
        raise OperationBlocked(verdict.reason)

    async def health(self) -> Any:
        return self._unwrap(await self._http.get("/health"))

    async def balances(self, country: str = "AR") -> Any:
        return await self.request("GET", f"/broker/accounts/{country}/balances")

    async def positions(self, country: str = "AR", valuation_currency: str | None = None) -> Any:
        return await self.request("GET", f"/broker/accounts/{country}/positions",
                                  params={"valuation_currency": valuation_currency})

    async def operations(self, start_date: str, end_date: str, *, symbol: str | None = None,
                         transaction_id: str | None = None, country: str = "all", state: str = "all") -> Any:
        return await self.request("GET", "/broker/accounts/activities/operations",
                                  params={"start_date": start_date, "end_date": end_date, "symbol": symbol,
                                          "transaction_id": transaction_id, "country": country, "state": state})

    async def asset(self, symbol: str, market: str = "BCBA") -> Any:
        return await self.request("GET", f"/broker/assets/{symbol}", params={"market": market})

    async def quote(self, symbol: str, market: str = "BCBA", term: str = "T1") -> Any:
        return await self.request("GET", f"/broker/market-data/{symbol}/quote", params={"market": market, "term": term})

    async def depth(self, symbol: str, market: str = "BCBA", term: str = "T1") -> Any:
        return await self.request("GET", f"/broker/market-data/{symbol}/depth", params={"market": market, "term": term})

    async def bars(self, symbol: str, start: dt.date | str, end: dt.date | str, market: str = "BCBA") -> Any:
        return await self.request("GET", f"/broker/market-data/{symbol}/bars",
                                  params={"market": market, "from": f"{start} 00:00:00", "to": f"{end} 23:59:59"})

    @staticmethod
    def order_body(symbol: str, side: str, *, quantity: float | None = None, notional: float | None = None,
                   limit_price: float | None = None, market_id: str = "BCBA", settlement_term: str = "T1",
                   due_date: dt.date | str | None = None) -> dict[str, Any]:
        if (quantity is None) == (notional is None):
            raise ValueError("Pasá quantity o notional, uno solo")
        return {"symbol": symbol.upper(), "market_id": market_id, "side": side,
                "order_type": "limit" if limit_price is not None else "market", "quantity": quantity,
                "notional": notional, "limit_price": limit_price, "settlement_term": settlement_term,
                "due_date": str(due_date or dt.date.today())}

    async def estimate_order(self, body: dict[str, Any]) -> Any:
        return await self.request("POST", "/broker/orders/estimate", json=body)

    async def create_order(self, body: dict[str, Any], *, human_approved: bool = False,
                           idempotency_key: str | None = None) -> Any:
        self.authorize("create_order", human_approved)
        return await self.request("POST", "/broker/orders", json=body,
                                  headers={"X-Idempotency-Key": idempotency_key or str(uuid.uuid4())})

    async def cancel_order(self, order_id: str, *, human_approved: bool = False) -> Any:
        self.authorize("cancel_order", human_approved)
        return await self.request("DELETE", f"/broker/orders/{order_id}")
