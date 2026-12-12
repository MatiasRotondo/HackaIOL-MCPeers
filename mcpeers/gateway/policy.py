from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cedarpy

from mcpeers.gateway import state

RULES_FILE = Path(__file__).with_name("reglas.cedar")

DEFAULTS: dict[str, Any] = {
    "activos_permitidos": ["SPY", "SPYD", "IBIT", "IBITD", "AAPL", "MELI", "GGAL", "YPFD", "AL30", "AL30D", "GD30", "GD30D"],
    "tope_orden": 500_000,
    "tope_diario": 1_000_000,
    "umbral_aprobacion": 100_000,
    "cooldown": 600,
    "respetar_horario": True,
}

UNLIMITED = 10**12
DEMO: dict[str, Any] = {"activos_permitidos": ["*"], "tope_orden": UNLIMITED, "tope_diario": UNLIMITED,
                        "umbral_aprobacion": UNLIMITED, "cooldown": 0, "respetar_horario": False}
DEMO_KINDS = ("mock", "mock-http", "sandbox")

READS = {"get_balance", "get_portfolio", "get_activities", "get_asset_quote", "get_asset_info", "get_price_history",
         "get_intraday_prices", "get_aum_evolution", "show_aum_evolution", "show_portfolio_treemap", "get_access_mode",
         "get_options_chain", "get_next_corporate_events", "get_caucion_rates", "get_caucion_rate",
         "get_caucion_guarantee_assets", "get_fixed_income_analytics", "simulate_fixed_income_by_amount",
         "simulate_fixed_income_by_nominals", "get_yield_curves", "get_yield_curve", "get_yield_curve_history",
         "get_yield_curve_instruments", "simulate_yield_curve", "show_yield_curve", "get_fci_funds", "get_order_status",
         "get_stop_loss_and_take_profit", "get_ddjj", "validate_order", "validate_caucion", "validate_fci_subscription",
         "validate_fci_redemption"}
ORDERS = {"place_order"}
OPERATIONS = {"cancel_order", "place_caucion", "subscribe_fci", "redeem_fci", "create_stop_loss_or_take_profit",
              "delete_stop_loss_or_take_profit"}


@dataclass(frozen=True)
class Rule:
    id: str
    reason: str
    level: str


@dataclass
class Decision:
    action: str
    rules: list[Rule] = field(default_factory=list)
    detail: str = ""

    @property
    def reason(self) -> str:
        text = " ".join(f"[{r.id}] {r.reason}" for r in self.rules) or self.detail
        return f"{text} {self.detail}".strip() if self.rules and self.detail else text


def demo_active(kind: str | None) -> bool:
    return kind in DEMO_KINDS


def params(kind: str | None = None) -> dict[str, Any]:
    env = os.environ.get("GATEWAY_RESPETAR_HORARIO")
    overrides = {"respetar_horario": env.strip().lower() not in ("0", "false", "no")} if env else {}
    base = {**DEFAULTS, **overrides, **state.read("parametros.json", {})}
    return {**base, **DEMO} if demo_active(kind) else base


def set_param(name: str, value: Any) -> dict[str, Any]:
    if name not in DEFAULTS:
        raise KeyError(f"No existe el parámetro {name}. Opciones: {', '.join(DEFAULTS)}")
    with state.locked():
        saved = state.read("parametros.json", {})
        saved[name] = value
        state.write("parametros.json", saved)
    return params()


def action_of(tool: str) -> str:
    if tool in READS:
        return "read"
    if tool in ORDERS:
        return "order"
    if tool in OPERATIONS:
        return "operate"
    if tool == "accept_ddjj":
        return "accept_ddjj"
    if tool == "update_access_mode":
        return "access_mode"
    return "unknown"


def load_rules() -> tuple[str, list[Rule]]:
    text = RULES_FILE.read_text(encoding="utf-8")
    rules = []
    for block in re.findall(r"((?:@\w+\(\"[^\"]*\"\)\s*)*)(?:permit|forbid)\s*\(", text):
        notes = dict(re.findall(r"@(\w+)\(\"([^\"]*)\"\)", block))
        rules.append(Rule(notes.get("id", f"regla{len(rules)}"), notes.get("reason", ""), notes.get("nivel", "deny")))
    return text, rules


def evaluate(principal: str, tool: str, context: dict[str, Any]) -> Decision:
    try:
        text, rules = load_rules()
        request = {"principal": f'Agent::"{principal}"', "action": f'Action::"{action_of(tool)}"',
                   "resource": 'Account::"iol"', "context": context}
        result = cedarpy.is_authorized(request, text, [])
        if result.diagnostics.errors:
            return Decision("deny", detail=f"No pude evaluar las reglas: {result.diagnostics.errors}")
        matched = [rules[int(r.removeprefix("policy"))] for r in result.diagnostics.reasons]
        if result.decision == cedarpy.Decision.Allow:
            return Decision("allow", matched)
        if matched and all(r.level == "ask" for r in matched):
            return Decision("ask", matched)
        if not matched:
            return Decision("deny", detail=f"Ninguna regla permite {tool}: lo no permitido se niega.")
        return Decision("deny", [r for r in matched if r.level != "ask"])
    except Exception as exc:
        return Decision("deny", detail=f"No pude evaluar las reglas ({type(exc).__name__}: {exc}).")


def summary(kind: str | None = None) -> dict[str, Any]:
    _, rules = load_rules()
    return {"modo": "demo" if demo_active(kind) else "normal", "parametros": params(kind), "reglas": [{"id": r.id, "motivo": r.reason, "nivel": r.level} for r in rules],
            "cedar": RULES_FILE.read_text(encoding="utf-8")}
