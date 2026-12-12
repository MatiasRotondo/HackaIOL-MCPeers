from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mcp import types
from mcp.shared.exceptions import NoBackChannelError

SCHEMA = {
    "type": "object",
    "properties": {"decision": {"type": "string", "enum": ["aprobar", "rechazar"], "title": "¿Aprobás?"}},
    "required": ["decision"],
}


class Unavailable(RuntimeError):
    pass


@dataclass
class Asker:
    ctx: Any
    params: Any
    pending: dict[str, types.ElicitRequest] = field(default_factory=dict)

    @property
    def responses(self) -> dict[str, Any]:
        return dict(getattr(self.params, "input_responses", None) or {})

    @property
    def state(self) -> str | None:
        return getattr(self.params, "request_state", None)

    async def ask(self, key: str, message: str, schema: dict[str, Any] | None = None) -> str | None:
        if key in self.responses:
            return _decision(self.responses[key])
        try:
            answer = await self.ctx.session.elicit_form(message, schema or SCHEMA, related_request_id=self.ctx.request_id)
            return _decision(answer)
        except NoBackChannelError:
            self.pending[key] = types.ElicitRequest(
                params=types.ElicitRequestFormParams(message=message, requested_schema=schema or SCHEMA))
            return None
        except Exception as exc:
            raise Unavailable(str(exc)) from exc

    def need(self, state: str) -> types.InputRequiredResult:
        return types.InputRequiredResult(input_requests=self.pending, request_state=state)


def _decision(answer: Any) -> str:
    action = getattr(answer, "action", None)
    if action == "accept" and answer.content:
        return str(answer.content.get("decision", "rechazar"))
    return "rechazar" if action == "decline" else "pendiente"
