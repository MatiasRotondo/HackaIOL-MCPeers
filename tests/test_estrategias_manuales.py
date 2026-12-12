from __future__ import annotations

import os
import tempfile
import unittest
from typing import Any
from unittest import mock

import anyio

from mcpeers.gateway import audit, mandates, notify, requests, state
from mcpeers.gateway.server import AGENT, Gateway

ORDER = {"asset": "SPY", "market": "BCBA", "side": "buy", "type": "limit", "settlement_term": "t1", "quantity": 1,
         "limit_price": 51.0}


def strategy(autonomous: bool) -> dict[str, Any]:
    return {"nombre": "SPY lunes", "activo": "SPY", "mercado": "BCBA", "lado": "buy", "dia_semana": 0,
            "dias_semana": [], "condiciones": [], "monto": {"tipo": "cantidad", "valor": 1},
            "mandato": {"activos": ["SPY"], "tope_orden_ars": 150000, "tope_diario_ars": 300000, "solo_limite": True,
                        "vence": "2099-03-31", "autonoma": autonomous}, "supuestos": []}


def sign(autonomous: bool, user: str = "ana") -> str:
    fid = mandates.request_signature("pedido", strategy(autonomous), AGENT, user)
    with state.as_user(user):
        record = mandates.pending_signatures()[fid]
        return (mandates.resolve_signature(fid, "firmar", record["codigo"], "tarjeta") or {})["mandato_id"]


class TestManualStrategies(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GATEWAY_STATE"] = self.tmp.name
        os.environ["IOL_TARGET"] = "mock"
        os.environ["GATEWAY_RESPETAR_HORARIO"] = "0"
        state.set_clock("2026-12-14T11:05:00")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def run_order(self, mid: str, after: Any = None) -> tuple[dict[str, Any], mock.AsyncMock, Gateway]:
        gw = Gateway()
        sent = mock.AsyncMock()
        async with anyio.create_task_group() as tg:
            await gw.pool.start(tg)
            with mock.patch.object(notify, "order", sent):
                result = (await gw.strategy_order(mid, dict(ORDER), ["se cumple"])).structured_content
                if after:
                    await after(gw, result)
            tg.cancel_scope.cancel()
        return result, sent, gw

    def executed(self) -> list[dict[str, Any]]:
        return [e for e in audit.entries() if e["evento"] == "ejecutada"]

    async def test_manual_strategy_waits_for_telegram_and_does_not_execute(self) -> None:
        result, sent, _ = await self.run_order(sign(False))
        self.assertEqual(result["resultado"], "pendiente")
        self.assertIn("no es autónoma", result["detalle"])
        sent.assert_awaited_once_with(result["pedido"])
        self.assertEqual(self.executed(), [])
        pending = requests.pending()[result["pedido"]]
        self.assertEqual((pending["usuario"], pending["mandato"]), ("ana", pending["mandato"]))

    async def test_approving_from_telegram_executes_the_order(self) -> None:
        async def approve(gw: Gateway, result: dict[str, Any]) -> None:
            pid = result["pedido"]
            record = requests.get(pid)
            outcome = await gw.settle(pid, "aprobar", record["tool"], record["args"], record["principal"], "telegram")
            self.assertFalse(outcome.is_error, outcome.content)

        _, _, _ = await self.run_order(sign(False), approve)
        done = self.executed()
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]["usuario"], "ana")

    async def test_rejecting_from_telegram_does_not_execute(self) -> None:
        async def reject(gw: Gateway, result: dict[str, Any]) -> None:
            record = requests.get(result["pedido"])
            await gw.settle(result["pedido"], "rechazar", record["tool"], record["args"], record["principal"], "telegram")

        await self.run_order(sign(False), reject)
        self.assertEqual(self.executed(), [])

    async def test_autonomous_strategy_executes_without_asking(self) -> None:
        result, sent, _ = await self.run_order(sign(True))
        self.assertEqual(result["resultado"], "ejecutada")
        sent.assert_not_awaited()
        self.assertEqual(requests.pending(), {})

    async def test_agent_cannot_make_a_manual_mandate_autonomous(self) -> None:
        mid = sign(False)
        stored = state.read(mandates.MANDATES, {})
        stored[mid]["autonoma"] = True
        state.write(mandates.MANDATES, stored)
        result, sent, _ = await self.run_order(mid)
        self.assertEqual(result["resultado"], "pendiente")
        sent.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()


class TestOrderExpiry(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GATEWAY_STATE"] = self.tmp.name
        state.set_clock("2026-12-14T11:05:00")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def create(self) -> str:
        with state.as_user("ana"):
            return requests.create("place_order", dict(ORDER), AGENT, "motivo", monto_ars=51000)

    def test_it_expires_after_ten_minutes(self) -> None:
        pid = self.create()
        self.assertEqual(requests.get(pid)["vence"][:16], "2026-12-14T11:15")
        state.set_clock("2026-12-14T11:14:00")
        self.assertIn(pid, requests.pending())
        state.set_clock("2026-12-14T11:16:00")
        self.assertEqual(requests.pending(), {})
        self.assertEqual(requests.get(pid)["estado"], "vencido")
        self.assertEqual([e["pedido"] for e in audit.entries() if e["evento"] == "pedido_vencido"], [pid])
        requests.pending()
        self.assertEqual(len([e for e in audit.entries() if e["evento"] == "pedido_vencido"]), 1)

    def test_an_expired_request_cannot_be_approved(self) -> None:
        pid = self.create()
        state.set_clock("2026-12-14T11:16:00")
        with self.assertRaises(KeyError) as caught:
            requests.resolve(pid, "aprobar", None, "telegram")
        self.assertIn("venció", str(caught.exception))
        self.assertIsNone(requests.approved_for("place_order", dict(ORDER), AGENT))

    def test_after_expiry_the_same_order_creates_a_new_request(self) -> None:
        first = self.create()
        state.set_clock("2026-12-14T11:16:00")
        self.assertNotEqual(self.create(), first)

    def test_it_expires_without_a_sweep_in_between(self) -> None:
        pid = self.create()
        state.set_clock("2026-12-14T11:30:00")
        self.assertEqual(requests.get(pid)["estado"], "vencido")

    def test_the_lifetime_comes_from_the_environment(self) -> None:
        with mock.patch.dict(os.environ, {"GATEWAY_PEDIDO_VENCE_SEGUNDOS": "60"}):
            pid = self.create()
            self.assertEqual(requests.get(pid)["vence"][:16], "2026-12-14T11:06")
            state.set_clock("2026-12-14T11:07:00")
            self.assertEqual(requests.pending(), {})
            self.assertEqual(requests.minutes(), "1")

    def test_invalid_values_fall_back_to_ten_minutes(self) -> None:
        for bad in ("abc", "0", "-5", ""):
            with mock.patch.dict(os.environ, {"GATEWAY_PEDIDO_VENCE_SEGUNDOS": bad}):
                self.assertEqual(requests.ttl(), 600)
