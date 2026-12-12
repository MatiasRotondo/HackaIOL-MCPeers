from __future__ import annotations

import json
import sys

import anyio
from mcp import Client, types

from mcpeers.gateway import audit, policy, requests, state


async def probe(url: str | None) -> None:
    from mcpeers.gateway.server import build

    async with Client(url or build(), client_info=types.Implementation(name="probar", version="1")) as c:
        names = sorted(t.name for t in (await c.list_tools()).tools)
        print(f"✅ Gateway ({'HTTP ' + url if url else 'en proceso'}): {len(names)} tools")
        balance = await c.call_tool("get_balance", {})
        print(f"✅ get_balance pasa por las reglas: {'error' if balance.is_error else 'permitido'}")
        for qty in (1, 2, 20):
            r = await c.call_tool("simular_orden", {"asset": "SPY", "side": "buy", "quantity": qty})
            d = r.structured_content
            print(f"✅ simular_orden {qty} SPY ({d['monto_ars']:,} ARS): {d['decision']} · {d['motivo'][:70]}")
        ddjj = await c.call_tool("accept_ddjj", {})
        print(f"✅ accept_ddjj bloqueada: {ddjj.is_error}")


def main(argv: list[str]) -> None:
    cmd = argv[0] if argv else "reglas"
    if cmd == "reloj":
        print(f"Reloj del Gateway: {state.set_clock(argv[1] if len(argv) > 1 else None).isoformat(timespec='minutes')}")
    elif cmd == "audit":
        print(json.dumps({**audit.verify(), "ultimas": audit.entries()[-10:]}, ensure_ascii=False, indent=2))
    elif cmd == "pendientes":
        print(json.dumps({pid: {k: v for k, v in p.items() if k != "codigo"} for pid, p in requests.pending().items()},
                         ensure_ascii=False, indent=2))
    elif cmd == "horario":
        on = (argv[1] if len(argv) > 1 else "si").strip().lower() not in ("no", "off", "0", "false")
        print(f"respetar_horario = {policy.set_param('respetar_horario', on)['respetar_horario']}")
    elif cmd == "demo-aviso":
        from mcpeers.gateway import demo

        name = state.clean_username(argv[1]) if len(argv) > 1 and argv[1] else None
        if len(argv) > 1 and argv[1] and name is None:
            sys.exit("Usuario inválido.")
        anyio.run(demo.notice, name)
        print(f"Aviso de demo creado{' para ' + name if name else ''}: Telegram (si está configurado) y "
              "revisar_pendientes en Claude Desktop.")
    elif cmd == "usuarios":
        from mcpeers.gateway import iol_link

        conectados = set(iol_link.linked_users())
        for name in state.users():
            print(f"{name}  {'conectado a IOL' if name in conectados else 'sin conexión'}")
    elif cmd == "desconectar":
        from mcpeers.gateway import iol_link

        name = state.clean_username(argv[1] if len(argv) > 1 else "")
        if name is None:
            sys.exit("Uso: desconectar <usuario>")
        iol_link.unlink(name)
        audit.record("usuario_desconectado", usuario=name)
        print(f"Desconecté a {name}: tiene que volver a conectar el conector.")
    elif cmd == "telegram":
        from mcpeers.gateway import notify

        chat = anyio.run(notify.link)
        print(f"TELEGRAM_CHAT_ID={chat}\nPonelo en el .env (y en el deploy, en SSM /mcpeers/TELEGRAM_CHAT_ID).")
    elif cmd == "probar":
        anyio.run(probe, argv[1] if len(argv) > 1 else None)
    else:
        summary = policy.summary()
        print(json.dumps(summary["parametros"], ensure_ascii=False, indent=2))
        for r in summary["reglas"]:
            print(f"  [{r['id']}] ({r['nivel']}) {r['motivo']}")


if __name__ == "__main__":
    main(sys.argv[1:])
