from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from mcp import types

EXTENSION = "io.modelcontextprotocol/ui"
MIME = "text/html;profile=mcp-app"
HTML = (Path(__file__).parent / "tarjeta.html").read_text(encoding="utf-8")
URI = f"ui://mcpeers/tarjeta-{hashlib.sha256(HTML.encode()).hexdigest()[:10]}.html"
META = {"ui": {"resourceUri": URI}, "ui/resourceUri": URI}
APP_ONLY = {"ui": {"resourceUri": URI, "visibility": ["app"]}}
SECRET_KEY = "mcpeers/codigos"

STANDARD = {"Column", "Row", "Card", "Text", "Divider", "Button"}
CUSTOM = {"Metric", "Table", "Badge", "Chart"}
VIEW_KINDS = (STANDARD | CUSTOM) - {"Button"}
MAX_COMPONENTS = 120


class Surface:
    def __init__(self) -> None:
        self.components: list[dict[str, Any]] = []

    def add(self, kind: str, **props: Any) -> str:
        cid = f"c{len(self.components)}"
        self.components.append({"id": cid, "component": {kind: props}})
        return cid

    def text(self, value: Any, hint: str = "body") -> str:
        return self.add("Text", text={"literalString": str(value)}, usageHint=hint)

    def column(self, *children: str) -> str:
        return self.add("Column", children={"explicitList": [c for c in children if c]})

    def row(self, *children: str) -> str:
        return self.add("Row", children={"explicitList": [c for c in children if c]})

    def card(self, *children: str) -> str:
        return self.add("Card", child=self.column(*children))

    def divider(self) -> str:
        return self.add("Divider")

    def badge(self, value: str, tone: str = "neutral") -> str:
        return self.add("Badge", text=value, tone=tone)

    def metric(self, label: str, value: Any) -> str:
        return self.add("Metric", label=label, value=str(value))

    def table(self, columns: list[str], rows: list[list[Any]]) -> str:
        return self.add("Table", columns=columns, rows=[[str(x) for x in r] for r in rows])

    def button(self, label: str, action: str, primary: bool = False, **context: Any) -> str:
        return self.add("Button", child=self.text(label), primary=primary,
                        action={"name": action, "context": [{"key": k, "value": {"literalString": str(v)}}
                                                            for k, v in context.items()]})

    def messages(self, root: str) -> list[dict[str, Any]]:
        return [{"surfaceUpdate": {"surfaceId": "main", "components": self.components}},
                {"beginRendering": {"surfaceId": "main", "root": root}}]


def resource() -> types.Resource:
    return types.Resource(uri=URI, name="Tarjeta del IOL Gateway", mime_type=MIME,
                          description="Renderer A2UI del IOL Gateway (MCP App)")


def read() -> types.ReadResourceResult:
    return types.ReadResourceResult(contents=[types.TextResourceContents(uri=URI, mime_type=MIME, text=HTML)])


def card(summary: str, surface: Surface, root: str, secrets: dict[str, str] | None = None,
         error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=summary)],
                                structured_content={"a2ui": surface.messages(root)},
                                meta={SECRET_KEY: secrets} if secrets else None, is_error=error)


def validate_view(messages: Any) -> list[str]:
    if not isinstance(messages, list) or len(messages) != 2:
        return ["la vista tiene que ser [surfaceUpdate, beginRendering]"]
    update = (messages[0] or {}).get("surfaceUpdate") or {}
    begin = (messages[1] or {}).get("beginRendering") or {}
    components = update.get("components")
    if not isinstance(components, list) or not components:
        return ["la vista no trae componentes"]
    if len(components) > MAX_COMPONENTS:
        return [f"la vista tiene más de {MAX_COMPONENTS} componentes"]
    errors, ids = [], set()
    for c in components:
        kinds = list((c.get("component") or {}).keys())
        if len(kinds) != 1 or kinds[0] not in VIEW_KINDS:
            errors.append(f"componente no permitido: {kinds}")
        ids.add(c.get("id"))
    if begin.get("root") not in ids:
        errors.append("beginRendering.root no existe")
    return errors
