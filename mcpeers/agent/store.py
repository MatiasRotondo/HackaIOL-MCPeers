from __future__ import annotations

import datetime as dt
from typing import Any

from mcpeers.gateway import state

FILE = "agente.json"


def today() -> str:
    return state.now().date().isoformat()


def load() -> dict[str, Any]:
    return state.read(FILE, {"evaluadas": {}})


def evaluated_on(mandate: dict[str, Any], day: str) -> bool:
    entry = load()["evaluadas"].get(mandate["mandato_id"])
    return bool(entry) and entry["fecha"] == day and entry["huella"] == mandate.get("huella")


def mark(mandate: dict[str, Any], day: str) -> None:
    data = load()
    data["evaluadas"][mandate["mandato_id"]] = {"fecha": day, "huella": mandate.get("huella"),
                                                "en": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    state.write(FILE, data)
