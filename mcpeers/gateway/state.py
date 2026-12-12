from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import re
from contextvars import ContextVar
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Argentina/Buenos_Aires")
USERNAME = re.compile(r"^[a-z0-9][a-z0-9_-]{2,31}$")
CURRENT_USER: ContextVar[str | None] = ContextVar("current_user", default=None)


def folder() -> Path:
    path = Path(os.environ.get("GATEWAY_STATE") or Path(__file__).resolve().parents[2] / "state")
    path.mkdir(parents=True, exist_ok=True)
    return path


def clean_username(raw: str) -> str | None:
    name = (raw or "").strip().lower()
    return name if USERNAME.match(name) else None


@contextmanager
def as_user(username: str | None) -> Iterator[None]:
    token = CURRENT_USER.set(username)
    try:
        yield
    finally:
        CURRENT_USER.reset(token)


def visible(record: dict[str, Any]) -> bool:
    user = CURRENT_USER.get()
    return user is None or record.get("usuario") == user


def user_folder(username: str) -> Path:
    name = clean_username(username)
    if name is None:
        raise ValueError("username inválido")
    path = folder() / "usuarios" / name
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def users() -> list[str]:
    base = folder() / "usuarios"
    return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.exists() else []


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
