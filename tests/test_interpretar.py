from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import unittest
from typing import Any

from starlette.testclient import TestClient

from mcpeers.agent import a2a, interpreter
from mcpeers.inversiones import signals
from mcpeers.inversiones import strategy as st

PEDIDO_1 = ("Quiero crear una estrategia que compre spy500 y apple 50/50 de mi cantidad disponible sin superar los 5m "
            "de pesos")
PEDIDO_2 = ("Comprar SPY y AAPL los lunes, martes, miércoles, jueves y viernes: $500.000 de SPY y $500.000 de AAPL "
            "cada día, hasta $5.000.000 en total. Cada orden requiere mi aprobación.")


def strategy(asset: str, **over: Any) -> dict[str, Any]:
    base = {"nombre": f"{asset} diario", "activo": asset, "mercado": "BCBA", "lado": "buy", "dia_semana": None,
            "dias_semana": [0, 1, 2, 3, 4], "condiciones": [], "monto": {"tipo": "ars", "valor": 500000},
            "mandato": {"activos": [asset], "tope_orden_ars": 500000, "tope_diario_ars": 500000, "solo_limite": True,
                        "vence": "2026-12-31", "autonoma": False},
            "supuestos": ["Los $5.000.000 totales no tienen campo propio: el tope diario es lo más cercano"]}
    return {**base, **over}


class Validator:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, tool: str, args: dict[str, Any] | None = None, **_: Any) -> Any:
        self.calls.append((tool, args or {}))
        if tool == "schema_estrategia":
            return st.SCHEMA
        errors = st.validate(args["estrategia"])
        return {"valida": not errors, "errores": errors, "descripcion": [] if errors else st.describe(args["estrategia"])}


class Gateway:
    def __init__(self) -> None:
        self.signed: list[dict[str, Any]] = []

    async def call(self, tool: str, args: dict[str, Any] | None = None, **_: Any) -> Any:
        self.signed.append(args or {})
        return {"firma_id": f"f{len(self.signed)}"}


class LLM:
    def __init__(self, *answers: dict[str, Any]) -> None:
        self.answers = list(answers)
        self.beta = self
        self.messages = self
        self.prompts: list[str] = []
        self.schemas: list[Any] = []

    async def create(self, **kwargs: Any) -> Any:
        self.prompts.append(kwargs["messages"][0]["content"])
        self.schemas.append(kwargs["output_config"]["format"]["schema"])
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        block = type("B", (), {"type": "text", "text": json.dumps(answer)})()
        return type("R", (), {"stop_reason": "end_turn", "content": [block]})()


def run(llm: LLM, request: str) -> tuple[dict[str, Any], Gateway, Validator]:
    os.environ["GATEWAY_AGENT_TOKEN"] = "t"
    gateway, validator = Gateway(), Validator()
    http = TestClient(a2a.build(a2a.Skills(gateway, validator, llm)))
    body = {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": {
        "role": "ROLE_USER", "metadata": {"skill": "interpretar_estrategia"},
        "parts": [{"data": {"pedido": request, "hoy": "2026-12-14", "usuario": "ana"}}]}}}
    task = http.post("/", json=body, headers={"Authorization": "Bearer t"}).json()["result"]["task"]
    return task, gateway, validator


def question(task: dict[str, Any]) -> str:
    return task["status"]["message"]["parts"][0]["text"]


class TestSchemaCauses(unittest.TestCase):
    def test_old_shape_cannot_say_every_weekday(self) -> None:
        old = strategy("SPY", dias_semana=[])
        self.assertEqual(st.validate(old), ["hace falta al menos una condición o un día de la semana"])

    def test_asset_that_is_not_in_the_mandate_is_rejected(self) -> None:
        bad = strategy("SPY", activo="SPY y AAPL")
        self.assertIn("el activo de la estrategia tiene que estar entre los activos del mandato", st.validate(bad))

    def test_weekday_list_satisfies_the_rule_and_is_described(self) -> None:
        good = strategy("SPY")
        self.assertEqual(st.validate(good), [])
        self.assertTrue(st.describe(good)[0].startswith("Los lunes, martes, miércoles, jueves y viernes: comprar SPY"))

    def test_weekday_list_is_validated_and_old_strategies_still_validate(self) -> None:
        self.assertTrue(st.validate(strategy("SPY", dias_semana=[7])))
        legacy = {k: v for k, v in strategy("SPY", dia_semana=0, dias_semana=[]).items() if k != "dias_semana"}
        self.assertEqual(st.validate(legacy), [])

    def test_evaluate_respects_the_weekday_list(self) -> None:
        good = strategy("SPY")
        tuesday, saturday = dt.date(2026, 12, 15), dt.date(2026, 12, 12)
        self.assertNotEqual(signals.evaluate(good, {}, tuesday).note, "hoy no es el día de la estrategia")
        self.assertEqual(signals.evaluate(good, {}, saturday).note, "hoy no es el día de la estrategia")


class TestPedido2(unittest.TestCase):
    def test_two_assets_and_five_days_become_two_signed_strategies(self) -> None:
        llm = LLM({"pregunta": None, "estrategias": [strategy("SPY"), strategy("AAPL")]})
        task, gateway, _ = run(llm, PEDIDO_2)
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertEqual([s["estrategia"]["activo"] for s in gateway.signed], ["SPY", "AAPL"])
        self.assertTrue(all(s["usuario"] == "ana" and s["pedido"] == PEDIDO_2 for s in gateway.signed))
        by_name = {a["name"]: a["parts"][0]["data"] for a in task["artifacts"]}
        self.assertEqual(by_name["estrategia"]["activo"], "SPY")
        self.assertEqual(len(by_name["estrategias"]), 2)
        self.assertEqual([f["firma_id"] for f in by_name["firmas"]], ["f1", "f2"])

    def test_model_gets_a_schema_that_can_hold_days_and_a_question(self) -> None:
        llm = LLM({"pregunta": None, "estrategias": [strategy("SPY")]})
        run(llm, PEDIDO_2)
        schema = llm.schemas[0]
        self.assertEqual(set(schema["required"]), {"pregunta", "estrategias"})
        self.assertIn("dias_semana", schema["properties"]["estrategias"]["items"]["properties"])

    def test_missing_days_on_first_try_are_repaired_without_inventing(self) -> None:
        llm = LLM({"pregunta": None, "estrategias": [strategy("SPY", dias_semana=[])]},
                  {"pregunta": None, "estrategias": [strategy("SPY")]})
        task, gateway, validator = run(llm, PEDIDO_2)
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertIn("hace falta al menos una condición", llm.prompts[1])
        self.assertIn("sin inventar", llm.prompts[1])
        self.assertEqual(len(gateway.signed), 1)


class TestPedido1(unittest.TestCase):
    def test_model_asks_when_the_request_has_no_schedule(self) -> None:
        llm = LLM({"pregunta": "¿Cuándo querés que compre: algún día de la semana o con alguna condición?",
                   "estrategias": []})
        task, gateway, _ = run(llm, PEDIDO_1)
        self.assertEqual(task["status"]["state"], "TASK_STATE_INPUT_REQUIRED")
        self.assertIn("¿Cuándo querés que compre", question(task))
        self.assertEqual(gateway.signed, [])

    def test_if_the_model_invents_nothing_valid_the_agent_asks(self) -> None:
        no_when = [strategy("SPY", dias_semana=[], monto={"tipo": "pct_saldo", "valor": 50}),
                   strategy("AAPL", dias_semana=[], monto={"tipo": "pct_saldo", "valor": 50})]
        task, gateway, _ = run(LLM({"pregunta": None, "estrategias": no_when}), PEDIDO_1)
        self.assertEqual(task["status"]["state"], "TASK_STATE_INPUT_REQUIRED")
        self.assertIn("¿Cuándo querés que opere?", question(task))
        self.assertIn("los lunes", question(task))
        self.assertEqual(gateway.signed, [])

    def test_wrong_asset_symbol_ends_in_a_question_about_the_symbol(self) -> None:
        wrong = strategy("SPY", activo="spy500")
        task, gateway, _ = run(LLM({"pregunta": None, "estrategias": [wrong]}), PEDIDO_1)
        self.assertEqual(task["status"]["state"], "TASK_STATE_INPUT_REQUIRED")
        self.assertIn("símbolo", question(task))
        self.assertEqual(gateway.signed, [])

    def test_empty_answer_without_question_asks_something(self) -> None:
        task, _, _ = run(LLM({"pregunta": None, "estrategias": []}), PEDIDO_1)
        self.assertEqual(task["status"]["state"], "TASK_STATE_INPUT_REQUIRED")
        self.assertTrue(question(task))

    def test_question_for_unknown_errors_lists_them(self) -> None:
        self.assertIn("algo raro", interpreter.question_for(["algo raro"]))


if __name__ == "__main__":
    unittest.main()
