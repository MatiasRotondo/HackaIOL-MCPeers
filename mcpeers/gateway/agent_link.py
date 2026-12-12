from __future__ import annotations

import os
import secrets
from typing import Any

import httpx


class AgentUnavailable(RuntimeError):
    pass


def url() -> str:
    return (os.environ.get("AGENT_URL") or "http://127.0.0.1:8768/").rstrip("/") + "/"


async def send(skill: str, data: dict[str, Any], context: str | None = None, timeout: float = 180) -> dict[str, Any]:
    token = os.environ.get("GATEWAY_AGENT_TOKEN")
    if not token:
        raise AgentUnavailable("falta GATEWAY_AGENT_TOKEN para hablar con el agente")
    message = {"messageId": secrets.token_hex(8), "contextId": context or secrets.token_hex(8), "role": "ROLE_USER",
               "parts": [{"data": data, "mediaType": "application/json"}], "metadata": {"skill": skill}}
    request = {"jsonrpc": "2.0", "id": secrets.token_hex(4), "method": "SendMessage", "params": {"message": message}}
    try:
        async with httpx.AsyncClient(timeout=timeout) as http:
            response = await http.post(url(), json=request, headers={"Authorization": f"Bearer {token}"})
            response.raise_for_status()
            body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AgentUnavailable(f"el agente de inversiones no responde por A2A ({exc})") from exc
    if "error" in body:
        raise AgentUnavailable(f"A2A {body['error'].get('code')}: {body['error'].get('message')}")
    result = body.get("result") or {}
    return result.get("task") or result


def completed(task: dict[str, Any]) -> bool:
    return (task.get("status") or {}).get("state") == "TASK_STATE_COMPLETED"


def needs_input(task: dict[str, Any]) -> bool:
    return (task.get("status") or {}).get("state") == "TASK_STATE_INPUT_REQUIRED"


def artifact(task: dict[str, Any], name: str) -> Any:
    for a in task.get("artifacts") or []:
        if a.get("artifactId") == name or a.get("name") == name:
            for part in a.get("parts") or []:
                if "data" in part:
                    return part["data"]
    return None


def status_text(task: dict[str, Any]) -> str:
    message = (task.get("status") or {}).get("message") or {}
    text = " ".join(p.get("text", "") for p in message.get("parts") or [] if p.get("text"))
    return text or (task.get("status") or {}).get("state", "sin estado")
