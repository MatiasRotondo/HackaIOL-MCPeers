from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

from mcpeers.agent import clients, store

LOCK = asyncio.Lock()


def log(message: str) -> None:
    print(f"[agente] {message}", file=sys.stderr, flush=True)


async def gather(gateway: clients.Remote, calls: list[dict[str, Any]], retries: int, wait: float,
                 user: str | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for call in calls:
        args = call.get("args") or {}
        data[clients.data_key(call["tool"], args)] = await gateway.call(call["tool"], args, retries=retries, wait=wait,
                                                                                   user=user)
    return data


async def chart_for(strategy: dict[str, Any], today: str, gateway: clients.Remote, inversiones: clients.Remote,
                    retries: int, wait: float, user: str | None) -> dict[str, Any] | None:
    try:
        needed = await inversiones.call("datos_grafico", {"estrategia": strategy, "hoy": today})
        data = await gather(gateway, needed.get("llamadas", []), retries, wait, user)
        built = await inversiones.call("armar_grafico", {"estrategia": strategy, "datos": data, "hoy": today})
        return built.get("grafico") or None
    except Exception as exc:
        log(f"no pude armar el gráfico de {strategy.get('nombre')}: {type(exc).__name__}: {exc}")
        return None


async def evaluate_mandate(mandate: dict[str, Any], today: str, gateway: clients.Remote, inversiones: clients.Remote,
                           retries: int = 0, wait: float = 5.0) -> str:
    strategy = mandate["estrategia"]
    name = strategy.get("nombre", mandate["mandato_id"])
    needed = await inversiones.call("datos_necesarios", {"estrategia": strategy, "hoy": today})
    data = await gather(gateway, needed.get("llamadas", []), retries, wait, mandate.get("usuario"))
    verdict = await inversiones.call("evaluar_estrategia", {"estrategia": strategy, "datos": data, "hoy": today})
    reasons = verdict.get("razones", [])
    if not verdict.get("dispara"):
        return f"{name}: no se cumple. {verdict.get('nota', '')}".strip()
    order = verdict.get("orden")
    chart = await chart_for(strategy, today, gateway, inversiones, retries, wait, mandate.get("usuario"))
    extra = {"grafico": chart} if chart else {}
    if order:
        result = await gateway.call("orden_de_estrategia", {"mandato_id": mandate["mandato_id"], "orden": order,
                                                           "razones": reasons, **extra}, retries=retries, wait=wait)
        return f"{name}: se cumple, pedí la orden al Gateway: {result.get('resultado')}. {result.get('detalle', '')}".strip()
    await gateway.call("avisar", {"mandato_id": mandate["mandato_id"], "razones": reasons, **extra}, retries=retries,
                       wait=wait)
    return f"{name}: se cumple, le avisé a la persona. {' '.join(reasons)}".strip()


async def evaluate_all(today: str, force: bool, gateway: clients.Remote, inversiones: clients.Remote,
                       retries: int = 0, wait: float = 5.0, user: str | None = None) -> list[str]:
    async with LOCK:
        listing = await gateway.call("mandatos_vigentes", {}, retries=retries, wait=wait)
        lines: list[str] = []
        for mandate in listing.get("mandatos", []):
            if user and mandate.get("usuario") != user:
                continue
            if not force and store.evaluated_on(mandate, today):
                continue
            try:
                lines.append(await evaluate_mandate(mandate, today, gateway, inversiones, retries, wait))
                store.mark(mandate, today)
            except clients.NotLinked:
                raise
            except Exception as exc:
                lines.append(f"{mandate.get('mandato_id')}: no pude evaluarla ({exc}).")
        return lines


async def run(every: float | None = None) -> None:
    every = every or float(os.environ.get("AGENT_EVERY", "60"))
    gateway, inversiones = clients.gateway(), clients.inversiones()
    waiting = False
    while True:
        try:
            for line in await evaluate_all(store.today(), False, gateway, inversiones):
                log(line)
            waiting = False
        except clients.NotLinked:
            if not waiting:
                log("la cuenta de IOL no está conectada: espero y reintento")
            waiting = True
        except Exception as exc:
            log(f"ciclo fallido, reintento en {every:.0f}s: {exc}")
        await asyncio.sleep(every)
