from __future__ import annotations

import datetime as dt
import hashlib
import os
import random
from dataclasses import dataclass, field
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

ASSETS: dict[str, dict[str, Any]] = {
    "SPY": {"nombre": "CEDEAR SPDR S&P 500", "tipo": "CEDEAR", "moneda": "ARS", "precio": 51000.0},
    "SPYD": {"nombre": "CEDEAR SPDR S&P 500 (USD)", "tipo": "CEDEAR", "moneda": "USD", "precio": 34.6},
    "IBIT": {"nombre": "CEDEAR iShares Bitcoin Trust", "tipo": "CEDEAR", "moneda": "ARS", "precio": 7580.0},
    "IBITD": {"nombre": "CEDEAR iShares Bitcoin Trust (USD)", "tipo": "CEDEAR", "moneda": "USD", "precio": 5.12},
    "AAPL": {"nombre": "CEDEAR Apple", "tipo": "CEDEAR", "moneda": "ARS", "precio": 17650.0},
    "MELI": {"nombre": "CEDEAR MercadoLibre", "tipo": "CEDEAR", "moneda": "ARS", "precio": 24300.0},
    "GGAL": {"nombre": "Grupo Financiero Galicia", "tipo": "ACCION", "moneda": "ARS", "precio": 7200.0},
    "YPFD": {"nombre": "YPF", "tipo": "ACCION", "moneda": "ARS", "precio": 48900.0},
    "AL30": {"nombre": "Bono Rep. Argentina 2030", "tipo": "BONO", "moneda": "ARS", "precio": 98200.0},
    "AL30D": {"nombre": "Bono Rep. Argentina 2030 (USD)", "tipo": "BONO", "moneda": "USD", "precio": 66.4},
    "GD30": {"nombre": "Bono Global 2030", "tipo": "BONO", "moneda": "ARS", "precio": 101500.0},
    "GD30D": {"nombre": "Bono Global 2030 (USD)", "tipo": "BONO", "moneda": "USD", "precio": 68.9},
}

COMMISSION = 0.005
MARKET_FEE = 0.0008
VAT = 0.21


def today() -> dt.date:
    return dt.date.fromisoformat(os.environ.get("MOCK_TODAY", "2026-12-11"))


def asset(symbol: str) -> dict[str, Any]:
    key = symbol.strip().upper()
    if key not in ASSETS:
        raise ToolError(f"El símbolo {symbol!r} no existe en el mock. Disponibles: {', '.join(sorted(ASSETS))}")
    return ASSETS[key]


def _seed(symbol: str) -> int:
    return int(hashlib.sha256(symbol.encode()).hexdigest()[:8], 16)


def history(symbol: str, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
    key = symbol.strip().upper()
    last = asset(key)["precio"]
    rng = random.Random(_seed(key))
    days = []
    d = today()
    while len(days) < 1500:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    closes = [last]
    for _ in days[1:]:
        closes.append(closes[-1] / (1 + rng.gauss(0.0004, 0.018)))
    bars = []
    for day, close in zip(reversed(days), reversed(closes)):
        if not start <= day <= end:
            continue
        open_ = close * (1 + rng.gauss(0, 0.006))
        bars.append({"fecha": day.isoformat(), "apertura": round(open_, 4),
                     "maximo": round(max(open_, close) * (1 + abs(rng.gauss(0, 0.005))), 4),
                     "minimo": round(min(open_, close) * (1 - abs(rng.gauss(0, 0.005))), 4),
                     "cierre": round(close, 4), "volumen": rng.randint(5000, 400000)})
    return bars


def costs(amount: float) -> dict[str, float]:
    commission = amount * COMMISSION
    fee = amount * MARKET_FEE
    vat = commission * VAT
    return {"comision": round(commission, 2), "derechos_de_mercado": round(fee, 2), "iva": round(vat, 2),
            "total_costos": round(commission + fee + vat, 2)}


@dataclass
class Account:
    cash: dict[str, float] = field(default_factory=lambda: {"ARS": 1_250_000.0, "USD": 0.0})
    holdings: dict[str, dict[str, float]] = field(default_factory=lambda: {
        "SPY": {"cantidad": 4, "ppc": 46800.0},
        "GGAL": {"cantidad": 30, "ppc": 6900.0},
        "IBIT": {"cantidad": 10, "ppc": 5830.0},
    })
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)
    next_id: int = 900100

    def check(self, symbol: str, side: str, quantity: float, price: float | None) -> dict[str, Any]:
        info = asset(symbol)
        side = side.strip().lower()
        if side not in ("buy", "sell"):
            raise ToolError("side tiene que ser buy o sell")
        if quantity <= 0:
            raise ToolError("la cantidad tiene que ser mayor a 0")
        unit = price if price else info["precio"]
        gross = round(unit * quantity, 2)
        fees = costs(gross)
        total = gross + fees["total_costos"] if side == "buy" else gross - fees["total_costos"]
        currency = info["moneda"]
        problems = []
        if side == "buy" and total > self.cash[currency]:
            problems.append(f"saldo insuficiente en {currency}: hay {self.cash[currency]:.2f} y hacen falta {total:.2f}")
        held = self.holdings.get(symbol.upper(), {}).get("cantidad", 0)
        if side == "sell" and quantity > held:
            problems.append(f"no alcanza la tenencia: hay {held} y querés vender {quantity}")
        return {"simbolo": symbol.upper(), "operacion": side, "cantidad": quantity, "precio": unit, "moneda": currency,
                "monto_bruto": gross, **fees, "total": round(total, 2), "valida": not problems, "problemas": problems,
                "requiere_ddjj": False}

    def place(self, symbol: str, side: str, quantity: float, price: float | None) -> dict[str, Any]:
        check = self.check(symbol, side, quantity, price)
        if not check["valida"]:
            raise ToolError("; ".join(check["problemas"]))
        key, currency = check["simbolo"], check["moneda"]
        if check["operacion"] == "buy":
            self.cash[currency] -= check["total"]
            h = self.holdings.setdefault(key, {"cantidad": 0, "ppc": 0.0})
            h["ppc"] = (h["ppc"] * h["cantidad"] + check["precio"] * quantity) / (h["cantidad"] + quantity)
            h["cantidad"] += quantity
        else:
            self.cash[currency] += check["total"]
            self.holdings[key]["cantidad"] -= quantity
            if self.holdings[key]["cantidad"] == 0:
                del self.holdings[key]
        self.next_id += 1
        order = {"order_id": str(self.next_id), "estado": "ejecutada (SIMULADA)", "fecha": today().isoformat(), **check}
        self.orders[order["order_id"]] = order
        return order
