from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from mcp import types

from mcpeers.a2ui import Surface

EXTENSION = "io.modelcontextprotocol/ui"
MIME = "text/html;profile=mcp-app"
HTML = (Path(__file__).parent / "tarjeta.html").read_text(encoding="utf-8")
PREFIX = "ui://mcpeers/tarjeta-"
URI = f"{PREFIX}{hashlib.sha256(HTML.encode()).hexdigest()[:10]}.html"
META = {"ui": {"resourceUri": URI}, "ui/resourceUri": URI}
APP_ONLY = {"ui": {"resourceUri": URI, "visibility": ["app"]}}
SECRET_KEY = "mcpeers/codigos"

STANDARD = {"Column", "Row", "Card", "Text", "Divider", "Button"}
CUSTOM = {"Metric", "Table", "Badge", "Chart", "Status"}
VIEW_KINDS = (STANDARD | CUSTOM) - {"Button"}
MAX_COMPONENTS = 120


def resource() -> types.Resource:
    return types.Resource(uri=URI, name="Tarjeta del IOL Gateway", mime_type=MIME,
                          description="Renderer A2UI del IOL Gateway (MCP App)")


def read(uri: str = URI) -> types.ReadResourceResult:
    return types.ReadResourceResult(contents=[types.TextResourceContents(uri=uri, mime_type=MIME, text=HTML)])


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
