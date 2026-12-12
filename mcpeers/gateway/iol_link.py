from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import anyio
import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from mcpeers.gateway import state

TOKENS = "iol_tokens.bin"
CLIENT = "iol_client.json"
FLOWS = "iol_flows.json"
FLOW_TTL = 600


class NotLinked(RuntimeError):
    pass


def iol_url() -> str:
    return (os.environ.get("IOL_MCP_URL") or "https://mcp.invertironline.com").rstrip("/")


def public_url() -> str:
    return (os.environ.get("GATEWAY_PUBLIC_URL") or "http://127.0.0.1:8766").rstrip("/")


def callback_url() -> str:
    return public_url() + "/oauth/callback"


def _key() -> bytes | None:
    raw = os.environ.get("GATEWAY_SECRET_KEY")
    return bytes.fromhex(raw) if raw else None


def _tokens_path(username: str) -> Any:
    return state.user_folder(username) / TOKENS


def _save_tokens(username: str, tokens: dict[str, Any]) -> None:
    data = json.dumps(tokens).encode()
    key = _key()
    if key:
        nonce = secrets.token_bytes(12)
        data = b"v1" + nonce + AESGCM(key).encrypt(nonce, data, None)
    path = _tokens_path(username)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def _load_tokens(username: str) -> dict[str, Any] | None:
    path = _tokens_path(username)
    if not path.exists():
        return None
    data = path.read_bytes()
    if data.startswith(b"v1"):
        key = _key()
        if not key:
            raise NotLinked("Los tokens de IOL están cifrados y falta GATEWAY_SECRET_KEY.")
        data = AESGCM(key).decrypt(data[2:14], data[14:], None)
    return json.loads(data)


def linked(username: str | None) -> bool:
    if not username:
        return False
    try:
        return _load_tokens(username) is not None
    except Exception:
        return False


def linked_users() -> list[str]:
    return [u for u in state.users() if linked(u)]


async def _metadata(http: httpx.AsyncClient) -> dict[str, Any]:
    response = await http.get(iol_url() + "/.well-known/oauth-authorization-server")
    response.raise_for_status()
    return response.json()


async def _client_id(http: httpx.AsyncClient, meta: dict[str, Any]) -> str:
    saved = state.read(CLIENT, {})
    if saved.get("redirect_uri") == callback_url() and saved.get("issuer") == meta["issuer"]:
        return saved["client_id"]
    response = await http.post(meta["registration_endpoint"], json={
        "client_name": "MCPeers IOL Gateway", "redirect_uris": [callback_url()],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none"})
    response.raise_for_status()
    client_id = response.json()["client_id"]
    state.write(CLIENT, {"client_id": client_id, "redirect_uri": callback_url(), "issuer": meta["issuer"]})
    return client_id


async def authorize_url(flow: str, username: str) -> str:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    async with httpx.AsyncClient(timeout=20) as http:
        meta = await _metadata(http)
        client_id = await _client_id(http, meta)
    with state.locked():
        flows = {k: v for k, v in state.read(FLOWS, {}).items() if v["created"] > time.time() - FLOW_TTL}
        flows[flow] = {"verifier": verifier, "created": time.time(), "username": username}
        state.write(FLOWS, flows)
    query = {"response_type": "code", "client_id": client_id, "redirect_uri": callback_url(), "state": flow,
             "code_challenge": challenge, "code_challenge_method": "S256", "resource": iol_url()}
    return meta["authorization_endpoint"] + "?" + urlencode(query)


async def _token_request(http: httpx.AsyncClient, meta: dict[str, Any], form: dict[str, str]) -> dict[str, Any]:
    response = await http.post(meta["token_endpoint"], data=form)
    if response.status_code >= 400:
        raise NotLinked(f"IOL rechazó el pedido de token ({response.status_code}): {response.text[:200]}")
    body = response.json()
    return {"access_token": body["access_token"], "refresh_token": body.get("refresh_token"),
            "expires_at": time.time() + float(body.get("expires_in") or 3600), "scope": body.get("scope")}


async def complete(code: str, flow: str) -> str:
    with state.locked():
        flows = state.read(FLOWS, {})
        pending = flows.pop(flow, None)
        state.write(FLOWS, flows)
    if not pending or pending["created"] < time.time() - FLOW_TTL:
        raise NotLinked("El login con IOL venció o no corresponde a este Gateway. Volvé a conectar.")
    async with httpx.AsyncClient(timeout=20) as http:
        meta = await _metadata(http)
        tokens = await _token_request(http, meta, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": callback_url(),
            "client_id": await _client_id(http, meta), "code_verifier": pending["verifier"], "resource": iol_url()})
    _save_tokens(pending["username"], tokens)
    return pending["username"]


_refreshing: dict[str, anyio.Lock] = {}


async def access_token(username: str, force_refresh: bool = False) -> str:
    seen = _load_tokens(username)
    if not seen:
        raise NotLinked("La cuenta de IOL todavía no está conectada al Gateway.")
    if not force_refresh and seen["expires_at"] >= time.time() + 60:
        return seen["access_token"]
    async with _refreshing.setdefault(username, anyio.Lock()):
        tokens = _load_tokens(username)
        if not tokens:
            raise NotLinked("La cuenta de IOL todavía no está conectada al Gateway.")
        if tokens["access_token"] != seen["access_token"] and tokens["expires_at"] >= time.time() + 60:
            return tokens["access_token"]
        if not tokens.get("refresh_token"):
            raise NotLinked("El acceso a IOL venció. Volvé a conectar la cuenta.")
        async with httpx.AsyncClient(timeout=20) as http:
            meta = await _metadata(http)
            fresh = await _token_request(http, meta, {
                "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                "client_id": await _client_id(http, meta), "resource": iol_url()})
        tokens = {**fresh, "refresh_token": fresh["refresh_token"] or tokens["refresh_token"]}
        _save_tokens(username, tokens)
        return tokens["access_token"]


def unlink(username: str) -> None:
    _tokens_path(username).unlink(missing_ok=True)
