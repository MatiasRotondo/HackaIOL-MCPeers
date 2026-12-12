from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Argentina/Buenos_Aires")


def folder() -> Path:
    path = Path(os.environ.get("GATEWAY_STATE") or Path(__file__).resolve().parents[2] / "state")
    path.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def locked() -> Iterator[None]:
    with (folder() / ".lock").open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def read(name: str, default: Any) -> Any:
    path = folder() / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write(name: str, data: Any) -> None:
    path = folder() / name
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def now() -> dt.datetime:
    clock = read("reloj.json", None)
    if clock:
        base = dt.datetime.fromisoformat(clock["base"])
        return base + (dt.datetime.now(TZ) - dt.datetime.fromisoformat(clock["fijado"]))
    return dt.datetime.now(TZ)


def set_clock(iso: str | None) -> dt.datetime:
    if iso is None:
        (folder() / "reloj.json").unlink(missing_ok=True)
    else:
        base = dt.datetime.fromisoformat(iso)
        base = base if base.tzinfo else base.replace(tzinfo=TZ)
        write("reloj.json", {"base": base.isoformat(), "fijado": dt.datetime.now(TZ).isoformat()})
    return now()
