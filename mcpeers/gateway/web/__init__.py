from __future__ import annotations

import html
from pathlib import Path
from string import Template

from starlette.requests import Request
from starlette.responses import HTMLResponse, Response

FOLDER = Path(__file__).resolve().parent
STYLES_PATH = "/oauth/estilos.css"
LOGO_PATH = "/oauth/logo-iol.svg"


def _template(name: str) -> Template:
    return Template((FOLDER / name).read_text(encoding="utf-8"))


def page(title: str, content: str, status: int = 200) -> HTMLResponse:
    body = _template("layout.html").substitute(titulo=html.escape(title), estilos=STYLES_PATH, logo=LOGO_PATH,
                                                     contenido=content)
    return HTMLResponse(body, status_code=status)


def message(title: str, text: str, status: int) -> HTMLResponse:
    content = _template("mensaje.html").substitute(titulo=html.escape(title), mensaje=html.escape(text))
    return page(title, content, status)


def username_form(flow: str, error: str = "", username: str = "", status: int = 200) -> HTMLResponse:
    note = f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    content = _template("usuario.html").substitute(flow=html.escape(flow, quote=True), error=note,
                                                   username=html.escape(username, quote=True))
    return page("Elegí tu usuario", content, status)


async def stylesheet(request: Request) -> Response:
    return Response((FOLDER / "estilos.css").read_text(encoding="utf-8"), media_type="text/css",
                    headers={"Cache-Control": "public, max-age=3600"})


async def logo(request: Request) -> Response:
    return Response((FOLDER / "logo-iol.svg").read_bytes(), media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=86400", "Content-Security-Policy": "script-src 'none'"})
