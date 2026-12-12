from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from urllib.parse import urlparse

REAL_API_URL = "https://api.iolinversiones.com"
REAL_MCP_URL = "https://mcp.invertironline.com"
MOCK_API_URL = "http://127.0.0.1:8765/api"
MOCK_MCP_URL = "http://127.0.0.1:8765/mcp"
TARGETS = ("mock", "mock-http", "sandbox", "real")
STRICTNESS = {"mock": 0, "sandbox": 1, "real": 2}
SERVER_NAME = {"mock": "iol-mock", "sandbox": "iol-sandbox", "real": "iol"}


class TargetError(ValueError):
    pass


def sandbox_hosts() -> set[str]:
    return {h.strip().lower() for h in os.environ.get("IOL_SANDBOX_HOSTS", "").split(",") if h.strip()}


def host_kind(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return "real"
    if host == "localhost":
        return "mock"
    try:
        if ipaddress.ip_address(host).is_loopback:
            return "mock"
    except ValueError:
        pass
    return "sandbox" if host in sandbox_hosts() else "real"


def declared(target: str | None) -> str:
    name = (target or os.environ.get("IOL_TARGET") or "mock").strip().lower()
    if name not in TARGETS:
        raise TargetError(f"IOL_TARGET inválido: {name!r}. Opciones: {', '.join(TARGETS)}")
    return name


@dataclass(frozen=True)
class Endpoint:
    target: str
    kind: str
    url: str

    @property
    def server_name(self) -> str:
        return SERVER_NAME[self.kind]


def resolve(target: str | None, service: str, url: str | None = None) -> Endpoint:
    name = declared(target)
    env_var = {"api": "IOL_API_URL", "mcp": "IOL_MCP_URL"}[service]
    defaults = {"api": {"mock": MOCK_API_URL, "mock-http": MOCK_API_URL, "real": REAL_API_URL},
                "mcp": {"mock-http": MOCK_MCP_URL, "real": REAL_MCP_URL}}[service]
    url = url or os.environ.get(env_var) or defaults.get(name)
    if not url:
        raise TargetError(f"IOL_TARGET={name} necesita {env_var} con la URL del simulador")
    actual = host_kind(url)
    if name == "sandbox" and actual == "mock":
        raise TargetError(f"{url} es local: para el mock usá IOL_TARGET=mock-http")
    if name == "sandbox" and actual != "sandbox":
        raise TargetError(f"{urlparse(url).hostname!r} no está en IOL_SANDBOX_HOSTS: no se trata como sandbox. "
                          "Agregalo ahí si es el simulador de la competencia")
    wanted = "mock" if name in ("mock", "mock-http") else name
    kind = max(wanted, actual, key=STRICTNESS.__getitem__)
    return Endpoint(name, kind, url.rstrip("/"))
