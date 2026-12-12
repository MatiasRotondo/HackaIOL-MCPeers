from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = Path(os.environ.get("TRADING_STATE") or ROOT / "state" / "trading")


def load_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.startswith(("IOL_", "TRADING_")) and value:
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))
    STATE.mkdir(parents=True, exist_ok=True)
