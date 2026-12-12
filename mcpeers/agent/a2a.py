from __future__ import annotations

import os
import secrets
import uuid
from typing import Any, Awaitable, Callable

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcpeers.agent import clients, interpreter, loop, store, views

COMPLETED = "TASK_STATE_COMPLETED"
FAILED = "TASK_STATE_FAILED"
INPUT_REQUIRED = "TASK_STATE_INPUT_REQUIRED"
UNAUTHORIZED = -32000
TASK_NOT_FOUND = -32001
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602

SKILLS = [
    {"id": "interpretar_estrategia", "name": "Interpretar estrategia",
     "description": "Convierte el pedido de la persona en una estrategia estructurada y pide su firma.",
     "tags": ["estrategias"]},
    {"id": "evaluar_ahora", "name": "Evaluar ahora",
     "description": "Evalúa en el momento las estrategias firmadas y vigentes, y pide o avisa lo que corresponda.",
     "tags": ["estrategias"]},
    {"id": "generar_vista", "name": "Generar vista",
     "description": "Arma una vista en A2UI con los datos de la persona.", "tags": ["ui"]},
]


def card() -> dict[str, Any]:
    return {"name": "Agente de inversiones",
            "description": "Interpreta pedidos y evalúa las estrategias firmadas. Informa y simula: no recomienda.",
            "version": "0.1.0",
            "supportedInterfaces": [{"url": os.environ.get("AGENT_URL", "http://agent:8768/"),
                                     "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}],
            "capabilities": {"streaming": False, "pushNotifications": False},
            "defaultInputModes": ["application/json"], "defaultOutputModes": ["application/json"],
            "skills": SKILLS}


def rpc_error(id_: Any, code: int, message: str, status: int = 200) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}, status_code=status)


def authorized(request: Request) -> bool:
    expected = os.environ.get("GATEWAY_AGENT_TOKEN", "")
    header = request.headers.get("authorization", "")
    scheme, _, given = header.partition(" ")
    if not expected or scheme.lower() != "bearer":
        return False
    return secrets.compare_digest(given.encode(), expected.encode())


def task(state: str, artifacts: list[dict[str, Any]] | None = None, reason: str | None = None,
         task_id: str | None = None) -> dict[str, Any]:
    status: dict[str, Any] = {"state": state}
    if reason:
        status["message"] = {"role": "ROLE_AGENT", "parts": [{"text": reason}]}
    return {"id": task_id or str(uuid.uuid4()), "contextId": str(uuid.uuid4()), "status": status,
            "artifacts": artifacts or []}


def artifact(name: str, data: Any) -> dict[str, Any]:
    return {"artifactId": str(uuid.uuid4()), "name": name, "parts": [{"data": data}]}


def payload(message: dict[str, Any]) -> dict[str, Any]:
    for part in message.get("parts", []):
        if isinstance(part.get("data"), dict):
            return part["data"]
    return {}


class Skills:
    def __init__(self, gateway: clients.Remote | None = None, inversiones: clients.Remote | None = None,
                 llm: Any = None) -> None:
        self.gateway = gateway or clients.gateway()
        self.inversiones = inversiones or clients.inversiones()
        self.llm = llm

    async def interpretar_estrategia(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        data = {**data, "hoy": data.get("hoy") or store.today()}
        result = await interpreter.interpret(data, self.gateway, self.inversiones, self.llm)
        return [artifact("estrategia", result["estrategias"][0]), artifact("estrategias", result["estrategias"]),
                artifact("firmas", result["firmas"])]

    async def evaluar_ahora(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        lines = await loop.evaluate_all(data.get("hoy") or store.today(), True, self.gateway, self.inversiones,
                                        retries=3, wait=2.0, user=data.get("usuario"))
        return [artifact("evaluacion", {"lineas": lines})]

    async def generar_vista(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        view = await views.build(str(data.get("pedido") or ""), data.get("hoy") or store.today(), self.gateway,
                                 data.get("usuario"))
        return [artifact("vista", view)]


class Agent:
    def __init__(self, skills: Skills | None = None) -> None:
        self.skills = skills or Skills()
        self.tasks: dict[str, dict[str, Any]] = {}

    async def send(self, params: dict[str, Any]) -> dict[str, Any]:
        message = params.get("message") or {}
        skill = (message.get("metadata") or {}).get("skill")
        handler: Callable[[dict[str, Any]], Awaitable[list[dict[str, Any]]]] | None = \
            getattr(self.skills, skill, None) if skill in {s["id"] for s in SKILLS} else None
        if handler is None:
            result = task(FAILED, reason=f"skill desconocido: {skill}")
        else:
            try:
                result = task(COMPLETED, await handler(payload(message)))
            except interpreter.NeedsInfo as exc:
                result = task(INPUT_REQUIRED, reason=exc.question)
            except NotImplementedError as exc:
                result = task(FAILED, reason=str(exc))
            except clients.NotLinked:
                result = task(FAILED, reason="La cuenta de IOL todavía no está conectada al Gateway.")
            except Exception as exc:
                result = task(FAILED, reason=f"{type(exc).__name__}: {exc}")
        self.tasks[result["id"]] = result
        return result

    async def handle(self, request: Request) -> JSONResponse:
        if not authorized(request):
            return rpc_error(None, UNAUTHORIZED, "no autorizado", 401)
        try:
            body = await request.json()
        except ValueError:
            return rpc_error(None, INVALID_REQUEST, "JSON inválido")
        if not isinstance(body, dict):
            return rpc_error(None, INVALID_REQUEST, "pedido inválido")
        id_, method, params = body.get("id"), body.get("method"), body.get("params") or {}
        if method == "SendMessage":
            if not isinstance(params.get("message"), dict):
                return rpc_error(id_, INVALID_PARAMS, "falta message")
            return JSONResponse({"jsonrpc": "2.0", "id": id_, "result": {"task": await self.send(params)}})
        if method == "GetTask":
            found = self.tasks.get(params.get("id", ""))
            if found is None:
                return rpc_error(id_, TASK_NOT_FOUND, "tarea no encontrada")
            return JSONResponse({"jsonrpc": "2.0", "id": id_, "result": found})
        return rpc_error(id_, METHOD_NOT_FOUND, f"método desconocido: {method}")


def build(skills: Skills | None = None) -> Starlette:
    agent = Agent(skills)

    async def agent_card(request: Request) -> JSONResponse:
        return JSONResponse(card())

    return Starlette(routes=[Route("/.well-known/agent-card.json", agent_card, methods=["GET"]),
                             Route("/", agent.handle, methods=["POST"])])
