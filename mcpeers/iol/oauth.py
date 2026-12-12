from __future__ import annotations

import json
import os
import sys
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import anyio
from mcp.client.auth import AuthorizationCodeResult, OAuthClientProvider
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

STATE_DIR = Path(__file__).resolve().parents[2] / "state"
CALLBACK_HOST = "127.0.0.1"
CALLBACK_PORT = int(os.environ.get("IOL_OAUTH_PORT", "8766"))
CALLBACK_PATH = "/callback"


class FileTokenStorage:
    def __init__(self, server_url: str) -> None:
        host = (urlparse(server_url).hostname or "unknown").replace(":", "_")
        self.path = STATE_DIR / f"iol_oauth_{host}.json"

    def _read(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    async def get_tokens(self) -> OAuthToken | None:
        raw = self._read().get("tokens")
        return OAuthToken.model_validate(raw) if raw else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self._write({**self._read(), "tokens": tokens.model_dump(mode="json", exclude_none=True)})

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        raw = self._read().get("client")
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._write({**self._read(), "client": client_info.model_dump(mode="json", exclude_none=True)})


async def _open_browser(url: str) -> None:
    print(f"[iol] Abrí este link para autorizar al Gateway en IOL:\n{url}", file=sys.stderr)
    webbrowser.open(url)


async def _wait_for_callback() -> AuthorizationCodeResult:
    result: dict[str, str] = {}
    done = anyio.Event()

    async def handle(stream: anyio.abc.SocketStream) -> None:
        async with stream:
            request = (await stream.receive(65536)).decode("latin-1")
            target = request.split(" ", 2)[1] if request.count(" ") >= 2 else "/"
            parsed = urlparse(target)
            if parsed.path != CALLBACK_PATH:
                await stream.send(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
                return
            params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            ok = "code" in params
            body = ("Listo, ya podés cerrar esta pestaña." if ok else
                    f"IOL no devolvió el código: {params.get('error', 'error desconocido')}").encode()
            await stream.send(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
                              + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
            result.update(params)
            done.set()

    listener = await anyio.create_tcp_listener(local_host=CALLBACK_HOST, local_port=CALLBACK_PORT)
    async with listener, anyio.create_task_group() as tg:
        tg.start_soon(listener.serve, handle)
        with anyio.fail_after(300):
            await done.wait()
        tg.cancel_scope.cancel()
    if "code" not in result:
        raise PermissionError(f"Autorización de IOL rechazada: {result.get('error', 'sin código')}")
    return AuthorizationCodeResult(code=result["code"], state=result.get("state"), iss=result.get("iss"))


def provider(server_url: str, storage: FileTokenStorage | None = None) -> OAuthClientProvider:
    metadata = OAuthClientMetadata(
        client_name="MCPeers IOL Gateway",
        redirect_uris=[f"http://{CALLBACK_HOST}:{CALLBACK_PORT}{CALLBACK_PATH}"],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
    )
    return OAuthClientProvider(server_url=server_url, client_metadata=metadata, storage=storage or FileTokenStorage(server_url),
                               redirect_handler=_open_browser, callback_handler=_wait_for_callback)
