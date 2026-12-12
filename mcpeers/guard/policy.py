from __future__ import annotations

import os
from dataclasses import dataclass

OPERATIVE = {
    "place_order", "cancel_order", "place_caucion", "subscribe_fci", "redeem_fci",
    "create_stop_loss_or_take_profit", "delete_stop_loss_or_take_profit", "accept_ddjj",
}
NEVER = {"accept_ddjj"}
REAL_SERVERS = {"iol"}


@dataclass(frozen=True)
class Verdict:
    decision: str
    reason: str


def split(tool_name: str) -> tuple[str | None, str]:
    if tool_name.startswith("mcp__"):
        parts = tool_name.split("__", 2)
        if len(parts) == 3:
            return parts[1], parts[2]
    return None, tool_name


def decide(tool_name: str, live: bool | None = None) -> Verdict:
    server, tool = split(tool_name)
    if tool in NEVER:
        return Verdict("deny", f"{tool} tiene efecto legal: ningún agente la llama nunca.")
    if tool not in OPERATIVE or server not in REAL_SERVERS:
        return Verdict("allow", "no es una operación contra la cuenta real")
    live = os.environ.get("IOL_LIVE") == "1" if live is None else live
    if not live:
        return Verdict("deny", f"{tool} contra la cuenta real está bloqueada: hace falta IOL_LIVE=1 y confirmación "
                               "humana. En desarrollo y en el demo, usá iol-mock.")
    return Verdict("ask", f"{tool} contra la cuenta REAL: necesita la confirmación explícita de un humano.")
