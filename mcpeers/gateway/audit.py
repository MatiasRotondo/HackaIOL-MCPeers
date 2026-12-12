from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any

from mcpeers.gateway import state

FILE = "audit.jsonl"
GENESIS = "0" * 64


def _digest(entry: dict[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def entries() -> list[dict[str, Any]]:
    path = state.folder() / FILE
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def record(event: str, **data: Any) -> dict[str, Any]:
    user = state.CURRENT_USER.get()
    if user and "usuario" not in data:
        data["usuario"] = user
    with state.locked():
        previous = entries()
        entry = {"n": len(previous), "ts": state.now().isoformat(timespec="seconds"), "evento": event, **data,
                 "prev": previous[-1]["hash"] if previous else GENESIS}
        entry["hash"] = _digest(entry)
        with (state.folder() / FILE).open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    return entry


def verify() -> dict[str, Any]:
    prev = GENESIS
    for entry in entries():
        if entry.get("prev") != prev or entry.get("hash") != _digest(entry):
            return {"integro": False, "roto_en": entry.get("n")}
        prev = entry["hash"]
    return {"integro": True, "entradas": len(entries())}


def orders_today(day: dt.date) -> list[dict[str, Any]]:
    return [e for e in entries() if e["evento"] == "ejecutada" and e.get("tool") == "place_order"
            and dt.datetime.fromisoformat(e["ts"]).date() == day and state.visible(e)]
