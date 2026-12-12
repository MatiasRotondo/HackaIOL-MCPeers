from __future__ import annotations

import json
import logging
import os
import secrets
import sys
from typing import Any, Awaitable, Callable

import anyio
import httpx

from mcpeers.gateway import mandates, requests, state

logging.getLogger("httpx").setLevel(logging.WARNING)

API = "https://api.telegram.org/bot{token}/{method}"
OFFSET = "telegram_offset.json"

Settle = Callable[[str, str, str], Awaitable[str]]


def configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


async def _api(method: str, payload: dict[str, Any], timeout: float = 20) -> Any:
    url = API.format(token=os.environ["TELEGRAM_BOT_TOKEN"], method=method)
    async with httpx.AsyncClient(timeout=timeout + 10) as http:
        response = await http.post(url, json=payload)
    body = response.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method}: {body.get('description')}")
    return body["result"]


CAPTION_LIMIT = 1024


async def _render(chart: Any) -> bytes | None:
    if not chart:
        return None
    try:
        from mcpeers.gateway import charts

        return await anyio.to_thread.run_sync(charts.render, chart)
    except Exception as exc:
        print(f"[notify] no pude dibujar el gráfico ({type(exc).__name__}): va solo el texto", file=sys.stderr)
        return None


async def _send_photo(png: bytes, text: str, markup: dict[str, Any] | None) -> None:
    url = API.format(token=os.environ["TELEGRAM_BOT_TOKEN"], method="sendPhoto")
    caption = text if len(text) <= CAPTION_LIMIT else text[:CAPTION_LIMIT - 1] + "…"
    data = {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "caption": caption}
    if markup:
        data["reply_markup"] = json.dumps(markup)
    async with httpx.AsyncClient(timeout=30) as http:
        response = await http.post(url, data=data, files={"photo": ("aviso.png", png, "image/png")})
    body = response.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram sendPhoto: {body.get('description')}")


async def _send(text: str, buttons: list[tuple[str, str]] | None = None, chart: Any = None) -> None:
    if not configured():
        print(f"[notify] Telegram no configurado: {text.splitlines()[0]}", file=sys.stderr)
        return
    markup = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in buttons]]} if buttons else None
    png = await _render(chart)
    if png:
        try:
            await _send_photo(png, text, markup)
            return
        except Exception as exc:
            print(f"[notify] no pude mandar la imagen de Telegram ({type(exc).__name__}): va solo el texto",
                  file=sys.stderr)
    payload: dict[str, Any] = {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text}
    if markup:
        payload["reply_markup"] = markup
    try:
        await _api("sendMessage", payload)
    except Exception as exc:
        print(f"[notify] no pude mandar el mensaje de Telegram ({type(exc).__name__})", file=sys.stderr)


def _ars(x: Any) -> str:
    return "$" + f"{float(x):,.0f}".replace(",", ".") if x else "?"


async def order(pid: str) -> None:
    p = requests.get(pid) or {}
    a = p.get("args", {})
    mandate = mandates.get(p.get("mandato") or "") or {}
    name = (mandate.get("estrategia") or {}).get("nombre", p.get("mandato") or "una estrategia")
    side = "comprar" if a.get("side") == "buy" else "vender"
    who = f"La estrategia «{name}» quiere" if p.get("mandato") else "Pediste"
    lines = [f"⏳ {who} {side} {a.get('quantity') or ''} {a.get('asset')} por {_ars(p.get('monto_ars'))}.",
             f"Por qué pide tu OK: {p.get('motivo', '')}"]
    lines.append(f"⏱️ Vence en {requests.minutes()} minutos.")
    if p.get("razones"):
        lines.append("Qué la disparó:\n" + "\n".join(f"• {r}" for r in p["razones"]))
    await _send("\n".join(lines), [("✅ Aprobar", f"o:{pid}:a:{p.get('codigo', '')[:20]}"),
                                   ("❌ Rechazar", f"o:{pid}:r:{p.get('codigo', '')[:20]}")], p.get("grafico"))


async def signature(fid: str) -> None:
    f = mandates.pending_signatures().get(fid) or {}
    lines = ["✍️ Una estrategia nueva espera tu firma.", f"Lo que pediste: «{f.get('pedido', '')}»",
             "Lo que entendió el agente:\n" + "\n".join(f"• {d}" for d in f.get("descripcion", [])),
             f"Vas a firmar exactamente esto · huella {f.get('huella', '')[:12]}"]
    await _send("\n".join(lines), [("✍️ Firmar", f"f:{fid}:a:{f.get('codigo', '')[:20]}"),
                                   ("❌ Rechazar", f"f:{fid}:r:{f.get('codigo', '')[:20]}")])


async def notice(mid: str, reasons: list[str], chart: Any = None, name: str | None = None) -> None:
    mandate = mandates.get(mid) or {}
    name = name or (mandate.get("estrategia") or {}).get("nombre", mid)
    await _send(f"🔔 Aviso de la estrategia «{name}»:\n" + "\n".join(f"• {r}" for r in reasons), None, chart)


def _code_ok(stored: str | None, given: str) -> bool:
    return bool(stored) and secrets.compare_digest(stored[:20].encode(), given.encode())


async def _handle(update: dict[str, Any], settle: Settle) -> None:
    query = update.get("callback_query") or {}
    if not query:
        return
    chat = str(((query.get("message") or {}).get("chat") or {}).get("id"))
    parts = str(query.get("data", "")).split(":")
    answer = "No es para vos."
    if chat == os.environ.get("TELEGRAM_CHAT_ID") and len(parts) == 4:
        kind, item, choice, code = parts
        try:
            if kind == "o" and _code_ok((requests.get(item) or {}).get("codigo"), code):
                answer = await settle(item, "aprobar" if choice == "a" else "rechazar", "telegram")
            elif kind == "f" and _code_ok((mandates.pending_signatures().get(item) or {}).get("codigo"), code):
                mandate = mandates.resolve_signature(item, "firmar" if choice == "a" else "rechazar", None, "telegram")
                answer = f"✍️ Firmada: mandato {mandate['mandato_id']}." if mandate else "❌ No la firmaste: no opera."
            else:
                answer = "Ese pedido ya no está pendiente."
        except Exception as exc:
            answer = f"⚠️ {exc}"
    await _api("answerCallbackQuery", {"callback_query_id": query["id"], "text": answer[:190]})
    message = query.get("message") or {}
    if message and answer != "No es para vos.":
        await _api("editMessageText", {"chat_id": message["chat"]["id"], "message_id": message["message_id"],
                                       "text": message.get("text", "") + "\n\n" + answer[:500]})


async def poll(settle: Settle) -> None:
    if not configured():
        return
    print("[notify] Telegram activo: aprobaciones de estrategias manuales por botones", file=sys.stderr)
    while True:
        offset = state.read(OFFSET, {}).get("offset", 0)
        try:
            updates = await _api("getUpdates", {"offset": offset, "timeout": 25, "allowed_updates": ["callback_query"]}, 25)
        except Exception as exc:
            print(f"[notify] Telegram: {exc}", file=sys.stderr)
            await anyio.sleep(5)
            continue
        for update in updates:
            try:
                await _handle(update, settle)
            except Exception as exc:
                print(f"[notify] no pude procesar un botón: {exc}", file=sys.stderr)
            state.write(OFFSET, {"offset": update["update_id"] + 1})


async def link(wait: float = 180) -> str:
    if not os.environ.get("TELEGRAM_BOT_TOKEN"):
        raise RuntimeError("Falta TELEGRAM_BOT_TOKEN: creá un bot con @BotFather y ponelo en el .env.")
    code = secrets.token_hex(3)
    me = await _api("getMe", {})
    print(f"Mandale a @{me['username']} este mensaje: /start {code}", file=sys.stderr)
    offset = 0
    with anyio.fail_after(wait):
        while True:
            updates = await _api("getUpdates", {"offset": offset, "timeout": 20, "allowed_updates": ["message"]}, 20)
            for update in updates:
                offset = update["update_id"] + 1
                message = update.get("message") or {}
                if (message.get("text") or "").strip() == f"/start {code}":
                    chat = str(message["chat"]["id"])
                    os.environ["TELEGRAM_CHAT_ID"] = chat
                    await _send("✅ Listo: acá te van a llegar las aprobaciones del IOL Gateway.")
                    await _api("getUpdates", {"offset": offset, "timeout": 0})
                    return chat
