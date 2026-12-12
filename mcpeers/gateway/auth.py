from __future__ import annotations

import hashlib
import html
import secrets
import time
from typing import Any
from urllib.parse import urlencode

from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
                                      RefreshToken, construct_redirect_uri)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from mcpeers.gateway import audit, iol_link, state

CLIENTS = "oauth_clients.json"
PENDING = "oauth_pending.json"
CODES = "oauth_codes.json"
TOKENS = "oauth_tokens.json"
ACCESS_TTL = 8 * 3600
REFRESH_TTL = 30 * 24 * 3600
CODE_TTL = 300
PENDING_TTL = 600


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _update(name: str, change: Any) -> Any:
    with state.locked():
        data = state.read(name, {})
        result = change(data)
        state.write(name, data)
    return result


def _page(title: str, message: str, status: int) -> HTMLResponse:
    body = (f"<!doctype html><meta charset='utf-8'><title>{html.escape(title)}</title>"
            f"<body style='font-family:sans-serif;max-width:520px;margin:80px auto'><h2>{html.escape(title)}</h2>"
            f"<p>{html.escape(message)}</p></body>")
    return HTMLResponse(body, status_code=status)


FORM = ("<!doctype html><meta charset='utf-8'><title>Elegí tu usuario</title>"
        "<body style='font-family:sans-serif;max-width:520px;margin:80px auto'><h2>Elegí tu usuario</h2>"
        "<p>Es el nombre con el que el Gateway guarda tu conexión con IOL, separada de la de otras personas. "
        "De 3 a 32 caracteres: letras minúsculas, números, guion y guion bajo.</p>"
        "<form method='post'><input type='hidden' name='flow' value='{flow}'>"
        "<input name='username' autofocus required minlength='3' maxlength='32' autocomplete='username' "
        "pattern='[a-z0-9][a-z0-9_\\-]{{2,31}}' style='font-size:1.1em;padding:6px'> "
        "<button style='font-size:1.1em;padding:6px 12px'>Continuar a IOL</button></form>{error}</body>")


def _form(flow: str, error: str = "", status: int = 200) -> HTMLResponse:
    note = f"<p style='color:#b00'>{html.escape(error)}</p>" if error else ""
    return HTMLResponse(FORM.format(flow=html.escape(flow, quote=True), error=note), status_code=status)


class GatewayAuth:
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        raw = state.read(CLIENTS, {}).get(client_id)
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        raw = client_info.model_dump(mode="json", exclude_none=True)
        _update(CLIENTS, lambda d: d.__setitem__(client_info.client_id, raw))
        audit.record("cliente_registrado", cliente=client_info.client_name, client_id=client_info.client_id)

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        flow = secrets.token_urlsafe(24)
        record = {"client_id": client.client_id, "params": params.model_dump(mode="json"), "created": time.time()}
        _update(PENDING, lambda d: d.__setitem__(flow, record))
        return iol_link.public_url() + "/oauth/usuario?" + urlencode({"flow": flow})

    async def username(self, request: Request) -> Response:
        data = await request.form() if request.method == "POST" else request.query_params
        flow = str(data.get("flow", ""))
        pending = state.read(PENDING, {}).get(flow)
        if not pending or pending["created"] < time.time() - PENDING_TTL:
            return _page("No pude continuar", "El pedido venció. Volvé a conectar el conector desde Claude Desktop.", 400)
        if request.method == "GET":
            return _form(flow)
        name = state.clean_username(str(data.get("username", "")))
        if name is None:
            return _form(flow, "Usuario inválido: de 3 a 32 caracteres, minúsculas, números, guion o guion bajo.", 400)
        if iol_link.linked(name):
            audit.record("usuario_rechazado", usuario=name, motivo="ya está conectado")
            return _form(flow, "Ese usuario ya tiene una cuenta de IOL conectada. Elegí otro, o pedí que lo desconecten.", 409)
        try:
            url = await iol_link.authorize_url(flow, name)
        except Exception as exc:
            return _page("No pude iniciar el login con IOL", str(exc), 502)
        return RedirectResponse(url, 303)

    async def callback(self, request: Request) -> Response:
        flow = request.query_params.get("state", "")
        pending = _update(PENDING, lambda d: d.pop(flow, None))
        if not pending:
            return _page("No pude completar la conexión", "El pedido venció o no es de este Gateway. Volvé a conectar "
                                                          "el conector desde Claude Desktop.", 400)
        params = AuthorizationParams.model_validate(pending["params"])
        if "code" not in request.query_params:
            error = request.query_params.get("error", "access_denied")
            return RedirectResponse(construct_redirect_uri(str(params.redirect_uri), error=error, state=params.state), 302)
        try:
            username = await iol_link.complete(request.query_params["code"], flow)
        except Exception as exc:
            return _page("IOL no autorizó la conexión", str(exc), 502)
        code = secrets.token_urlsafe(32)
        grant = AuthorizationCode(code=code, scopes=params.scopes or [], expires_at=time.time() + CODE_TTL,
                                  client_id=pending["client_id"], code_challenge=params.code_challenge,
                                  redirect_uri=params.redirect_uri,
                                  redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                                  resource=params.resource, subject=username)
        _update(CODES, lambda d: d.__setitem__(_hash(code), grant.model_dump(mode="json")))
        audit.record("cuenta_iol_conectada", client_id=pending["client_id"], usuario=username)
        return RedirectResponse(construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state), 302)

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str
                                      ) -> AuthorizationCode | None:
        raw = state.read(CODES, {}).get(_hash(authorization_code))
        if not raw or raw["client_id"] != client.client_id or raw["expires_at"] < time.time():
            return None
        return AuthorizationCode.model_validate(raw)

    def _issue(self, client_id: str, username: str, scopes: list[str], resource: str | None) -> OAuthToken:
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = int(time.time())
        common = {"client_id": client_id, "scopes": scopes, "resource": resource, "subject": username}

        def store(d: dict[str, Any]) -> None:
            d[_hash(access)] = {"kind": "access", "token": access, "expires_at": now + ACCESS_TTL, **common}
            d[_hash(refresh)] = {"kind": "refresh", "token": refresh, "expires_at": now + REFRESH_TTL, **common}

        _update(TOKENS, store)
        return OAuthToken(access_token=access, expires_in=ACCESS_TTL, refresh_token=refresh,
                          scope=" ".join(scopes) or None)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        _update(CODES, lambda d: d.pop(_hash(authorization_code.code), None))
        return self._issue(client.client_id, authorization_code.subject, authorization_code.scopes,
                           authorization_code.resource)

    def _load(self, token: str, kind: str) -> dict[str, Any] | None:
        raw = state.read(TOKENS, {}).get(_hash(token))
        if not raw or raw["kind"] != kind or raw["expires_at"] < time.time():
            return None
        return raw

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        raw = self._load(refresh_token, "refresh")
        if not raw or raw["client_id"] != client.client_id:
            return None
        return RefreshToken.model_validate({k: v for k, v in raw.items() if k != "kind"})

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        _update(TOKENS, lambda d: d.pop(_hash(refresh_token.token), None))
        return self._issue(client.client_id, refresh_token.subject, scopes or refresh_token.scopes,
                           refresh_token.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        raw = self._load(token, "access")
        if not raw or not iol_link.linked(raw.get("subject")):
            return None
        return AccessToken.model_validate({k: v for k, v in raw.items() if k != "kind"})

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        _update(TOKENS, lambda d: d.pop(_hash(token.token), None))
