from __future__ import annotations

import datetime as dt
import secrets
import time
import uuid
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse

from mcpeers.mock import market

PREFIX = "/api"
ACCESS_TTL = 900
REFRESH_TTL = 30 * 24 * 3600
MARKETS = {"BCBA", "NYSE", "NASDAQ"}
COUNTRY_CURRENCY = {"AR": "ARS", "US": "USD"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details


def _now() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=-3))).isoformat(timespec="milliseconds")


def _envelope(request: Request, status: int, data: Any = None, error: dict | None = None) -> JSONResponse:
    trace = str(uuid.uuid4())
    meta = {"timestamp": dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "path": request.url.path.removeprefix(PREFIX), "method": request.method, "status_code": status,
            "trace_id": trace}
    return JSONResponse({"meta": meta, "data": None if error else data, "error": error}, status_code=status,
                        headers={"X-IOL-Trace-ID": trace, "X-Mock": "iol-mock"})


class RestMock:
    def __init__(self, account: market.Account) -> None:
        self.account = account
        self.access: dict[str, float] = {}
        self.refresh: dict[str, float] = {}
        self.idempotency: dict[str, dict[str, Any]] = {}

    def _issue(self) -> dict[str, Any]:
        access, refresh = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        now = time.time()
        self.access[access] = now + ACCESS_TTL
        self.refresh[refresh] = now + REFRESH_TTL
        expires_at = dt.datetime.fromtimestamp(now + ACCESS_TTL, dt.UTC).isoformat(timespec="seconds")
        return {"access_token": access, "refresh_token": refresh, "expires_in": ACCESS_TTL,
                "expires_at": expires_at.replace("+00:00", "Z"), "token_type": "bearer"}

    def _require_auth(self, request: Request) -> None:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else ""
        if self.access.get(token, 0) < time.time():
            raise ApiError(401, "UNAUTHORIZED", "Token inválido o vencido")

    async def _body(self, request: Request) -> dict[str, Any]:
        try:
            body = await request.json()
        except ValueError as exc:
            raise ApiError(400, "INVALID_BODY", "El body tiene que ser JSON") from exc
        if not isinstance(body, dict):
            raise ApiError(400, "INVALID_BODY", "El body tiene que ser un objeto JSON")
        return body

    def token(self, body: dict[str, Any]) -> dict[str, Any]:
        grant = body.get("grant_type")
        if grant == "password":
            if not body.get("username") or not body.get("password"):
                raise ApiError(400, "INVALID_GRANT", "Faltan username o password")
            return self._issue()
        if grant == "refresh_token":
            if self.refresh.pop(str(body.get("refresh_token")), 0) < time.time():
                raise ApiError(401, "INVALID_REFRESH_TOKEN", "Refresh token inválido o vencido")
            return self._issue()
        raise ApiError(400, "UNSUPPORTED_GRANT_TYPE", "grant_type tiene que ser password o refresh_token")

    @staticmethod
    def _cash_block(currency: str, amount: float) -> dict[str, Any]:
        terms = lambda v: {"t0": v, "t1": 0, "t2": 0, "t3": 0}
        value = round(amount, 2)
        return {"currency": currency, "totals": terms(value), "available": terms(value), "committed": terms(0),
                "available_for_withdrawal": value}

    def balances(self, country: str) -> dict[str, Any]:
        country = country.upper()
        if country not in COUNTRY_CURRENCY:
            raise ApiError(400, "INVALID_COUNTRY", "country tiene que ser AR o US")
        if country == "US":
            return {"usd": self._cash_block("USD", 0.0)}
        return {"ars": self._cash_block("ARS", self.account.cash.get("ARS", 0.0)),
                "usd": self._cash_block("USD", self.account.cash.get("USD", 0.0))}

    def positions(self, country: str) -> dict[str, Any]:
        if country.upper() not in COUNTRY_CURRENCY:
            raise ApiError(400, "INVALID_COUNTRY", "country tiene que ser AR o US")
        items = []
        if country.upper() == "AR":
            for symbol, h in self.account.holdings.items():
                info = market.asset(symbol)
                last = self.account.price_of(symbol)
                items.append({"symbol": symbol, "description": info["nombre"], "market_id": "BCBA",
                              "quantity": h["cantidad"], "average_price": round(h["ppc"], 2),
                              "last_price": last, "currency": info["moneda"],
                              "market_value": market.amount(symbol, last, h["cantidad"]),
                              "pnl_percent": round((last / h["ppc"] - 1) * 100, 2) if h["ppc"] else 0.0})
        currency = COUNTRY_CURRENCY[country.upper()]
        total = sum(i["market_value"] for i in items if i["currency"] == currency)
        return {"account": country.upper(), "total_market_value": round(total, 2), "currency": currency,
                "positions": items, "positions_count": len(items)}

    def quote(self, symbol: str, market_id: str, term: str = "T1") -> dict[str, Any]:
        info = market.asset(symbol)
        bars = market.history(symbol, market.today() - dt.timedelta(days=7), market.today())
        prev = bars[-2]["cierre"] if len(bars) > 1 else info["precio"]
        price = self.account.price_of(symbol)
        last = bars[-1] if bars else {"apertura": price, "maximo": price, "minimo": price, "volumen": 0}
        return {"symbol": symbol.upper(), "market": market_id, "settlement_term": term, "currency": info["moneda"],
                "prices": {"current": price, "open": last["apertura"], "close": prev, "high": last["maximo"],
                           "low": last["minimo"], "previous_close": prev},
                "change": {"amount": round(price - prev, 4), "percent": round((price / prev - 1) * 100, 4)},
                "volume": {"shares": last["volumen"], "amount": market.amount(symbol, price, last["volumen"])},
                "lot_size": market.lot_size(symbol), "last_updated": _now(), "maturity_date": None}

    def depth(self, symbol: str, market_id: str, term: str = "T1") -> dict[str, Any]:
        price = self.account.price_of(symbol)
        lot = market.lot_size(symbol)
        bids = [{"price": round(price * (0.9985 - 0.001 * i), 4), "size": 50 * lot * (i + 1), "position": i + 1}
                for i in range(5)]
        asks = [{"price": round(price * (1.0015 + 0.001 * i), 4), "size": 50 * lot * (i + 1), "position": i + 1}
                for i in range(5)]
        return {"symbol": symbol.upper(), "market": market_id, "settlement_term": term, "bids": bids, "asks": asks,
                "lot_size": lot, "last_updated": _now()}

    def bars(self, symbol: str, start: str, end: str) -> list[dict[str, Any]]:
        try:
            d0 = dt.datetime.strptime(start, "%Y-%m-%d %H:%M:%S").date()
            d1 = dt.datetime.strptime(end, "%Y-%m-%d %H:%M:%S").date()
        except ValueError as exc:
            raise ApiError(400, "INVALID_DATE", "from y to van con formato yyyy-MM-dd HH:mm:ss") from exc
        return [{"timestamp": f"{b['fecha']} 00:00:00", "open": b["apertura"], "high": b["maximo"], "low": b["minimo"],
                 "close": b["cierre"], "volume": b["volumen"]} for b in market.history(symbol, d0, d1)]

    def _order_params(self, body: dict[str, Any]) -> tuple[str, str, float, float | None, str]:
        symbol, side = str(body.get("symbol", "")), str(body.get("side", "")).lower()
        if body.get("market_id") not in MARKETS:
            raise ApiError(400, "INVALID_MARKET", "market_id tiene que ser BCBA, NYSE o NASDAQ")
        order_type = body.get("order_type")
        if order_type not in ("limit", "market"):
            raise ApiError(400, "INVALID_ORDER_TYPE", "order_type tiene que ser limit o market")
        if body.get("settlement_term", "T1") not in ("T0", "T1", "T2"):
            raise ApiError(400, "INVALID_TERM", "settlement_term tiene que ser T0, T1 o T2")
        if (body.get("quantity") is None) == (body.get("notional") is None):
            raise ApiError(400, "INVALID_QUANTITY", "Mandá quantity o notional, uno solo")
        limit = body.get("limit_price")
        if order_type == "limit" and not limit:
            raise ApiError(400, "MISSING_LIMIT_PRICE", "Las órdenes limit necesitan limit_price")
        price = float(limit) if order_type == "limit" else self.account.price_of(symbol)
        quantity = body.get("quantity")
        if quantity is None:
            quantity = int(float(body["notional"]) // (price / market.lot_size(symbol)))
        return symbol, side, float(quantity), price, order_type

    def estimate(self, body: dict[str, Any]) -> dict[str, Any]:
        symbol, side, quantity, price, _ = self._order_params(body)
        if side not in ("buy", "sell"):
            raise ApiError(400, "INVALID_SIDE", "side tiene que ser buy o sell")
        currency = market.asset(symbol)["moneda"]
        gross = market.amount(symbol, price, quantity)
        fees = market.costs(gross, self.account.commission_rate, self.account.market_fee_rate)
        money = lambda v, cur=currency: {"currency": cur, "value": v}
        return {"amount": money(gross), "commission": money(fees["comision"]),
                "regulatory_fees": {"vat": money(fees["iva"]), "market_fee": money(fees["derechos_de_mercado"])}}

    def create_order(self, body: dict[str, Any], key: str | None) -> dict[str, Any]:
        if not key:
            raise ApiError(400, "MISSING_IDEMPOTENCY_KEY", "Falta el header X-Idempotency-Key (UUID v4)")
        try:
            uuid.UUID(key, version=4)
        except ValueError as exc:
            raise ApiError(400, "INVALID_IDEMPOTENCY_KEY", "X-Idempotency-Key tiene que ser un UUID v4") from exc
        if key in self.idempotency:
            return self.idempotency[key]
        symbol, side, quantity, price, order_type = self._order_params(body)
        last = self.account.price_of(symbol)
        resting = order_type == "limit" and ((side == "buy" and price < last) or (side == "sell" and price > last))
        try:
            if resting:
                check = self.account.check(symbol, side, quantity, price)
                if not check["valida"]:
                    raise ToolError("; ".join(check["problemas"]))
                self.account.next_id += 1
                order = {"order_id": str(self.account.next_id), "estado": "pendiente (SIMULADA)",
                         "fecha": market.today().isoformat(), **check}
                self.account.orders[order["order_id"]] = order
            else:
                order = self.account.place(symbol, side, quantity, price)
        except ToolError as exc:
            raise ApiError(422, "ORDER_REJECTED", str(exc)) from exc
        order["status"] = "pending" if resting else "completed"
        order["order_type"] = order_type
        order["market_id"] = body["market_id"]
        result = {"order_id": order["order_id"], "successful_purchase": True,
                  "messages": ["Orden pendiente (SIMULADA)" if resting else "Orden ejecutada (SIMULADA)"]}
        self.idempotency[key] = result
        return result

    def cancel_order(self, order_id: str) -> dict[str, Any]:
        order = self.account.orders.get(order_id)
        if not order:
            raise ApiError(404, "ORDER_NOT_FOUND", f"No existe la orden {order_id}")
        if order.get("status") != "pending":
            raise ApiError(409, "ORDER_NOT_CANCELLABLE", "Solo se cancelan órdenes pendientes o en proceso")
        order["status"], order["estado"] = "cancelled", "cancelada (SIMULADA)"
        return {"order_id": order_id, "status": "cancelled"}

    def operations(self, start: str | None, end: str | None, symbol: str | None, order_id: str | None) -> list[dict]:
        if not start or not end:
            raise ApiError(400, "MISSING_DATES", "start_date y end_date son obligatorios")
        out = []
        for o in self.account.orders.values():
            if not start <= o["fecha"] <= end:
                continue
            if symbol and o["simbolo"] != symbol.upper():
                continue
            if order_id and o["order_id"] != order_id:
                continue
            status = o.get("status", "completed")
            out.append({"order_id": o["order_id"], "symbol": o["simbolo"], "market_id": o.get("market_id", "BCBA"),
                        "side": o["operacion"], "status": status, "date": o["fecha"],
                        "order": {"quantity": o["cantidad"], "price": o["precio"], "type": o.get("order_type", "limit")},
                        "executed": {"quantity": o["cantidad"] if status == "completed" else 0,
                                     "price": o["precio"] if status == "completed" else None,
                                     "amount": o["total"] if status == "completed" else 0}})
        return out


def register(mcp: MCPServer, account: market.Account) -> RestMock:
    api = RestMock(account)

    def route(path: str, method: str, auth: bool = True):
        def wrap(fn):
            async def handler(request: Request) -> JSONResponse:
                try:
                    if auth:
                        api._require_auth(request)
                    status, data = await fn(request)
                    return _envelope(request, status, data)
                except ApiError as e:
                    return _envelope(request, e.status, error={"message": e.message, "code": e.code,
                                                               "details": e.details})
                except ToolError as e:
                    return _envelope(request, 404, error={"message": str(e), "code": "NOT_FOUND", "details": None})
                except Exception as e:
                    return _envelope(request, 500, error={"message": str(e), "code": "INTERNAL", "details": None})
            mcp.custom_route(PREFIX + path, methods=[method], name=f"{method} {path}")(handler)
            return fn
        return wrap

    @route("/health", "GET", auth=False)
    async def health(r: Request):
        return 200, {"status": "ok", "version": "mock"}

    @route("/auth/token", "POST", auth=False)
    async def token(r: Request):
        return 200, api.token(await api._body(r))

    @route("/broker/accounts/{country}/balances", "GET")
    async def balances(r: Request):
        return 200, api.balances(r.path_params["country"])

    @route("/broker/accounts/{country}/positions", "GET")
    async def positions(r: Request):
        return 200, api.positions(r.path_params["country"])

    @route("/broker/accounts/activities/operations", "GET")
    async def operations(r: Request):
        q = r.query_params
        return 200, api.operations(q.get("start_date"), q.get("end_date"), q.get("symbol"), q.get("transaction_id"))

    @route("/broker/assets/{symbol}", "GET")
    async def asset(r: Request):
        info = market.asset(r.path_params["symbol"])
        return 200, {"symbol": r.path_params["symbol"].upper(), "description": info["nombre"], "type": info["tipo"],
                     "currency": info["moneda"], "market_id": r.query_params.get("market", "BCBA"), "lot_size": market.lot_size(r.path_params["symbol"])}

    @route("/broker/market-data/{symbol}/quote", "GET")
    async def quote(r: Request):
        q = r.query_params
        return 200, api.quote(r.path_params["symbol"], q.get("market", "BCBA"), q.get("term", "T1"))

    @route("/broker/market-data/{symbol}/depth", "GET")
    async def depth(r: Request):
        q = r.query_params
        return 200, api.depth(r.path_params["symbol"], q.get("market", "BCBA"), q.get("term", "T1"))

    @route("/broker/market-data/{symbol}/bars", "GET")
    async def bars(r: Request):
        q = r.query_params
        return 200, api.bars(r.path_params["symbol"], q.get("from", ""), q.get("to", ""))

    @route("/broker/orders/estimate", "POST")
    async def estimate(r: Request):
        return 200, api.estimate(await api._body(r))

    @route("/broker/orders", "POST")
    async def create_order(r: Request):
        return 201, api.create_order(await api._body(r), r.headers.get("x-idempotency-key"))

    @route("/broker/orders/{order_id}", "DELETE")
    async def cancel_order(r: Request):
        return 200, api.cancel_order(r.path_params["order_id"])

    return api
