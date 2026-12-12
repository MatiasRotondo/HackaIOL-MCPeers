from __future__ import annotations

import argparse
import asyncio
import os
import sys

import uvicorn

from mcpeers.agent import a2a, loop


async def serve(host: str, port: int, every: float | None, with_loop: bool) -> None:
    server = uvicorn.Server(uvicorn.Config(a2a.build(), host=host, port=port, log_level="warning"))
    tasks = [asyncio.create_task(server.serve())]
    if with_loop:
        tasks.append(asyncio.create_task(loop.run(every)))
    print(f"[agente] A2A en http://{host}:{port}/ · ciclo cada {every or os.environ.get('AGENT_EVERY', '60')}s",
          file=sys.stderr, flush=True)
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)


def main() -> None:
    ap = argparse.ArgumentParser(prog="mcpeers.agent")
    ap.add_argument("--host", default=os.environ.get("AGENT_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=8768)
    ap.add_argument("--every", type=float, default=None)
    ap.add_argument("--sin-ciclo", action="store_true")
    a = ap.parse_args()
    if not os.environ.get("GATEWAY_AGENT_TOKEN"):
        sys.exit("[agente] Falta GATEWAY_AGENT_TOKEN: sin token no se puede autenticar con el Gateway.")
    asyncio.run(serve(a.host, a.port, a.every, not a.sin_ciclo))


if __name__ == "__main__":
    main()
