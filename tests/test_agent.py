from __future__ import annotations

import os
import tempfile
import unittest
from typing import Any
from unittest import mock

from starlette.testclient import TestClient

from mcpeers.agent import a2a, clients, interpreter, loop

TOKEN = "t0ken"
STRATEGY = {"nombre": "SPY", "activo": "SPY"}


class Stub:
    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, tool: str, args: dict[str, Any] | None = None, user: str | None = None, **_: Any) -> Any:
        self.calls.append((tool, args or {}))
        self.users = [*getattr(self, "users", []), (tool, user)]
        value = self.responses[tool]
        if isinstance(value, Exception):
            raise value
        return value


def mandate(autonomous: bool) -> dict[str, Any]:
    return {"mandato_id": "m1", "estrategia": STRATEGY, "huella": "h", "autonoma": autonomous}


def inversiones(fires: bool) -> Stub:
    return Stub({"datos_necesarios": {"llamadas": [{"tool": "get_balance", "args": {}}]},
                 "evaluar_estrategia": {"dispara": fires, "razones": ["r"], "nota": "n",
                                        "orden": {"asset": "SPY", "side": "buy"} if fires else None}})


class TestLoop(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GATEWAY_STATE"] = self.tmp.name

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_autonomous_fires_orders_once_per_day(self) -> None:
        gw = Stub({"mandatos_vigentes": {"mandatos": [mandate(True)]}, "get_balance": {"x": 1},
                   "orden_de_estrategia": {"resultado": "ejecutada", "detalle": "ok"}})
        inv = inversiones(True)
        first = await loop.evaluate_all("2026-12-14", False, gw, inv)
        second = await loop.evaluate_all("2026-12-14", False, gw, inv)
        forced = await loop.evaluate_all("2026-12-14", True, gw, inv)
        self.assertEqual((len(first), len(second), len(forced)), (1, 0, 1))
        self.assertEqual([c[0] for c in gw.calls].count("orden_de_estrategia"), 2)

    async def test_without_order_it_only_warns(self) -> None:
        gw = Stub({"mandatos_vigentes": {"mandatos": [mandate(False)]}, "get_balance": {}, "avisar": {"ok": True}})
        inv = inversiones(True)
        inv.responses["evaluar_estrategia"] = {"dispara": True, "razones": ["r"], "orden": None, "nota": ""}
        await loop.evaluate_all("2026-12-14", False, gw, inv)
        self.assertIn("avisar", [c[0] for c in gw.calls])
        self.assertNotIn("orden_de_estrategia", [c[0] for c in gw.calls])

    async def test_reads_go_with_the_owner_of_each_mandate(self) -> None:
        mine = {**mandate(True), "mandato_id": "m1", "usuario": "ana"}
        theirs = {**mandate(True), "mandato_id": "m2", "usuario": "beto"}
        gw = Stub({"mandatos_vigentes": {"mandatos": [mine, theirs]}, "get_balance": {},
                   "orden_de_estrategia": {"resultado": "ejecutada"}})
        await loop.evaluate_all("2026-12-14", False, gw, inversiones(True))
        self.assertEqual([u for t, u in gw.users if t == "get_balance"], ["ana", "beto"])
        gw.users, gw.calls = [], []
        await loop.evaluate_all("2026-12-14", True, gw, inversiones(True), user="beto")
        self.assertEqual([u for t, u in gw.users if t == "get_balance"], ["beto"])

    async def test_failure_is_not_marked_and_retried(self) -> None:
        gw = Stub({"mandatos_vigentes": {"mandatos": [mandate(True)]}, "get_balance": clients.ToolError("get_balance", "x")})
        lines = await loop.evaluate_all("2026-12-14", False, gw, inversiones(False))
        self.assertIn("no pude evaluarla", lines[0])
        gw.responses["get_balance"] = {}
        self.assertEqual(len(await loop.evaluate_all("2026-12-14", False, gw, inversiones(False))), 1)

    async def test_not_linked_propagates(self) -> None:
        gw = Stub({"mandatos_vigentes": clients.NotLinked("no")})
        with self.assertRaises(clients.NotLinked):
            await loop.evaluate_all("2026-12-14", False, gw, inversiones(False))


class FakeLLM:
    def __init__(self, stop: str = "end_turn") -> None:
        self.stop = stop
        self.beta = self
        self.messages = self
        self.kwargs: dict[str, Any] = {}

    async def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        block = type("B", (), {"type": "text", "text": '{"nombre": "SPY"}'})()
        return type("R", (), {"stop_reason": self.stop, "content": [block]})()


class TestA2A(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["GATEWAY_AGENT_TOKEN"] = TOKEN
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GATEWAY_STATE"] = self.tmp.name
        self.gw = Stub({"pedir_firma": {"firma_id": "f1"}})
        self.inv = Stub({"schema_estrategia": {"type": "object"},
                         "validar_estrategia": {"valida": True, "errores": [], "descripcion": ["d"]}})
        self.llm = FakeLLM()
        self.http = TestClient(a2a.build(a2a.Skills(self.gw, self.inv, self.llm)))
        self.auth = {"Authorization": f"Bearer {TOKEN}"}

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def send(self, skill: str, data: dict[str, Any]) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "id": 1, "method": "SendMessage",
                "params": {"message": {"role": "ROLE_USER", "parts": [{"data": data}], "metadata": {"skill": skill}}}}
        return self.http.post("/", json=body, headers=self.auth).json()

    def test_card_is_public(self) -> None:
        card = self.http.get("/.well-known/agent-card.json").json()
        self.assertEqual([s["id"] for s in card["skills"]], ["interpretar_estrategia", "evaluar_ahora", "generar_vista"])

    def test_requires_valid_token(self) -> None:
        body = {"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {"id": "x"}}
        for headers in ({}, {"Authorization": "Bearer otro"}, {"Authorization": TOKEN}):
            self.assertIn("error", self.http.post("/", json=body, headers=headers).json())

    def test_interpret_returns_strategy_and_asks_signature(self) -> None:
        out = self.send("interpretar_estrategia", {"pedido": "comprá SPY", "hoy": "2026-12-14"})["result"]["task"]
        self.assertEqual(out["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertEqual(out["artifacts"][0]["parts"][0]["data"], {"nombre": "SPY"})
        self.assertEqual(self.gw.calls[0][0], "pedir_firma")
        self.assertEqual(self.llm.kwargs["model"], "claude-sonnet-5-5")
        self.assertNotIn("thinking", self.llm.kwargs)
        self.assertNotIn("tool_choice", self.llm.kwargs)

    def test_invalid_strategy_fails_without_asking_signature(self) -> None:
        self.inv.responses["validar_estrategia"] = {"valida": False, "errores": ["mal"]}
        out = self.send("interpretar_estrategia", {"pedido": "x"})["result"]["task"]
        self.assertEqual(out["status"]["state"], "TASK_STATE_FAILED")
        self.assertEqual(self.gw.calls, [])

    def test_refusal_fails(self) -> None:
        self.llm.stop = "refusal"
        out = self.send("interpretar_estrategia", {"pedido": "x"})["result"]["task"]
        self.assertEqual(out["status"]["state"], "TASK_STATE_FAILED")

    def test_generar_vista_returns_the_view_artifact(self) -> None:
        async def build(request: str, today: str, gateway: Any) -> dict[str, Any]:
            return {"a2ui": [], "resumen": request}

        with mock.patch.object(a2a.views, "build", build):
            out = self.send("generar_vista", {"pedido": "x"})["result"]["task"]
        self.assertEqual(out["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertEqual(out["artifacts"][0]["name"], "vista")
        self.assertEqual(out["artifacts"][0]["parts"][0]["data"]["resumen"], "x")

    def test_get_task(self) -> None:
        task_id = self.send("otro", {})["result"]["task"]["id"]
        body = {"jsonrpc": "2.0", "id": 2, "method": "GetTask", "params": {"id": task_id}}
        self.assertEqual(self.http.post("/", json=body, headers=self.auth).json()["result"]["id"], task_id)

    def test_unknown_skill_fails(self) -> None:
        out = self.send("otro", {})["result"]["task"]
        self.assertEqual(out["status"]["state"], "TASK_STATE_FAILED")


class TestInterpreterPrompt(unittest.TestCase):
    def test_correction_includes_previous(self) -> None:
        text = interpreter.prompt({"hoy": "2026-12-14", "pedido": "p", "anterior": {"a": 1}, "correccion": "más corto"})
        self.assertIn('"a": 1', text)
        self.assertIn("más corto", text)


if __name__ == "__main__":
    unittest.main()
