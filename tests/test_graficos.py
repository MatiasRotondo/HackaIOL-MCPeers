from __future__ import annotations

import datetime as dt
import math
import os
import tempfile
import unittest
from typing import Any
from unittest import mock

from mcpeers.agent import loop
from mcpeers.gateway import cards, chartdata, charts, mandates, notify, requests, state, ui
from mcpeers.gateway.server import AGENT, Gateway, bounded
from mcpeers.inversiones import grafico
from mcpeers.inversiones import signals as sg

TODAY = dt.date(2026, 12, 14)


def strategy(**over: Any) -> dict[str, Any]:
    base = {"nombre": "SPY en baja", "activo": "SPY", "mercado": "BCBA", "lado": "buy", "dia_semana": 0,
            "dias_semana": [], "condiciones": [{"tipo": "media_movil", "activo": "SPY", "operador": "mayor",
                                                "umbral_pct": None, "semanas": 10, "par": None, "contra_activo": None,
                                                "contra_par": None}],
            "monto": {"tipo": "cantidad", "valor": 1},
            "mandato": {"activos": ["SPY"], "tope_orden_ars": 150000, "tope_diario_ars": 300000, "solo_limite": True,
                        "vence": "2027-03-31", "autonoma": False}, "supuestos": []}
    return {**base, **over}


def readings(held: float | None = 104.0, days: int = 200) -> dict[str, Any]:
    bars = [{"date": (TODAY - dt.timedelta(days=i)).isoformat(), "close": round(100 + 8 * math.sin(i / 9) + (200 - i) * 0.05, 2)}
            for i in range(days, 0, -1) if (TODAY - dt.timedelta(days=i)).weekday() < 5]
    out: dict[str, Any] = {}
    for call in grafico.needed(strategy(), TODAY):
        if call["tool"] == "get_price_history":
            out[call["clave"]] = {"bars": bars}
        elif call["tool"] == "get_asset_quote":
            out[call["clave"]] = {"trade": {"lot_price": {"value": 112.4, "currency": "ARS"}}, "units_per_lot": 1}
        else:
            out[call["clave"]] = {"positions": [{"asset": {"symbol": "SPY"}, "average_entry_lot_price": held}] if held else []}
    return out


class TestChartData(unittest.TestCase):
    def test_needed_asks_for_quote_history_and_portfolio(self) -> None:
        self.assertEqual([c["tool"] for c in grafico.needed(strategy(), TODAY)],
                         ["get_asset_quote", "get_price_history", "get_portfolio"])

    def test_build_computes_metrics_reference_lines_and_gain(self) -> None:
        spec = grafico.build(strategy(), readings(), TODAY)
        titles = {m["titulo"]: m["valor"] for m in spec["metricas"]}
        self.assertEqual(titles["Precio"], "ARS 112,40")
        self.assertEqual(titles["Ganancia desde tu compra"], "+8,1 %")
        self.assertIn("Variación semanal", titles)
        self.assertEqual(spec["compra"], 104.0)
        self.assertEqual(spec["lineas"][0]["nombre"], "Media de 10 semanas")
        self.assertLessEqual(len(spec["serie"]["puntos"]), grafico.MAX_POINTS)

    def test_no_gain_without_holding_and_none_without_history(self) -> None:
        spec = grafico.build(strategy(), readings(held=None), TODAY)
        self.assertIsNone(spec["compra"])
        self.assertNotIn("Ganancia desde tu compra", [m["titulo"] for m in spec["metricas"]])
        self.assertIsNone(grafico.build(strategy(), readings(days=2), TODAY))

    def test_accepts_the_agents_compact_json_keys(self) -> None:
        compact = {k.replace(": ", ":"): v for k, v in readings().items()}
        self.assertIsNotNone(grafico.build(strategy(), compact, TODAY))
        self.assertTrue(all(sg.key(c["tool"], c["args"]) == c["clave"] for c in grafico.needed(strategy(), TODAY)))


class TestRender(unittest.TestCase):
    def spec(self) -> dict[str, Any]:
        return grafico.build(strategy(), readings(), TODAY)

    def test_renders_a_png(self) -> None:
        png = charts.render(self.spec())
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertGreater(len(png), 5000)

    def test_bad_specs_render_nothing_instead_of_failing(self) -> None:
        for bad in (None, "x", {}, {"serie": {}}, {"serie": {"puntos": [["2026-01-01", 1]]}},
                    {"serie": {"puntos": [["no-fecha", 1], ["2026-01-02", float("nan")]]}}):
            self.assertIsNone(charts.render(bad))

    def test_input_is_sanitized_and_bounded(self) -> None:
        spec = self.spec()
        spec["serie"]["puntos"] = spec["serie"]["puntos"] * 10 + [["2026-12-12", "x"], ["2026-12-13", None]]
        spec["lineas"] = [{"nombre": "n" * 500, "valor": float("inf")}] * 20 + spec["lineas"]
        spec["metricas"] = [{"titulo": "t" * 500, "valor": "v" * 500}] * 20
        spec["titulo"] = "<script>alert(1)</script>" * 20
        data = chartdata.clean(spec)
        self.assertLessEqual(len(data["points"]), chartdata.MAX_POINTS)
        self.assertLessEqual(len(data["metrics"]), chartdata.MAX_METRICS)
        self.assertLessEqual(len(data["titulo"]), 80)
        self.assertIsNotNone(charts.render(spec))

    def test_oversized_charts_are_dropped_by_the_gateway(self) -> None:
        self.assertIsNotNone(bounded(self.spec()))
        self.assertIsNone(bounded({"x": "y" * 70000}))
        self.assertIsNone(bounded("no es un dict"))


class TestTelegram(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ.update({"GATEWAY_STATE": self.tmp.name, "TELEGRAM_BOT_TOKEN": "tok", "TELEGRAM_CHAT_ID": "1"})
        self.spec = grafico.build(strategy(), readings(), TODAY)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_notice_goes_as_a_photo_with_the_text_as_caption(self) -> None:
        with mock.patch.object(notify, "_send_photo", mock.AsyncMock()) as photo, \
                mock.patch.object(notify, "_api", mock.AsyncMock()) as api:
            await notify.notice("m1", ["SPY bajó"], self.spec)
        png, text, markup = photo.await_args.args
        self.assertEqual(png[:4], b"\x89PNG")
        self.assertIn("SPY bajó", text)
        self.assertIsNone(markup)
        api.assert_not_awaited()

    async def test_without_chart_it_is_plain_text(self) -> None:
        with mock.patch.object(notify, "_send_photo", mock.AsyncMock()) as photo, \
                mock.patch.object(notify, "_api", mock.AsyncMock()) as api:
            await notify.notice("m1", ["SPY bajó"])
        photo.assert_not_awaited()
        self.assertEqual(api.await_args.args[0], "sendMessage")

    async def test_if_the_photo_fails_the_text_still_arrives(self) -> None:
        with mock.patch.object(notify, "_send_photo", mock.AsyncMock(side_effect=RuntimeError("boom"))), \
                mock.patch.object(notify, "_api", mock.AsyncMock()) as api:
            await notify.notice("m1", ["SPY bajó"], self.spec)
        self.assertEqual(api.await_args.args[0], "sendMessage")
        self.assertIn("SPY bajó", api.await_args.args[1]["text"])

    async def test_a_broken_chart_does_not_block_the_notice(self) -> None:
        with mock.patch.object(notify, "_send_photo", mock.AsyncMock()) as photo, \
                mock.patch.object(notify, "_api", mock.AsyncMock()) as api:
            await notify.notice("m1", ["SPY bajó"], {"serie": "roto"})
        photo.assert_not_awaited()
        api.assert_awaited_once()

    async def test_order_approval_keeps_its_buttons_on_the_photo(self) -> None:
        pid = requests.create("place_order", {"asset": "SPY", "side": "buy", "quantity": 1}, AGENT, "motivo",
                              monto_ars=51000, grafico=self.spec)
        with mock.patch.object(notify, "_send_photo", mock.AsyncMock()) as photo:
            await notify.order(pid)
        markup = photo.await_args.args[2]
        self.assertEqual([b["text"] for b in markup["inline_keyboard"][0]], ["✅ Aprobar", "❌ Rechazar"])

    async def test_caption_is_cut_to_telegrams_limit(self) -> None:
        sent: dict[str, Any] = {}

        class Client:
            def __init__(self, **_: Any) -> None:
                pass

            async def __aenter__(self) -> "Client":
                return self

            async def __aexit__(self, *_: Any) -> None:
                return None

            async def post(self, url: str, data: dict[str, Any], files: dict[str, Any]) -> Any:
                sent.update(url=url, data=data, files=files)
                return mock.Mock(json=lambda: {"ok": True, "result": {}})

        with mock.patch.object(notify.httpx, "AsyncClient", Client):
            await notify._send_photo(b"png", "x" * 3000, None)
        self.assertTrue(sent["url"].endswith("/sendPhoto"))
        self.assertEqual(len(sent["data"]["caption"]), notify.CAPTION_LIMIT)
        self.assertNotIn("reply_markup", sent["data"])


def kinds(result: Any) -> list[str]:
    components = result.structured_content["a2ui"][0]["surfaceUpdate"]["components"]
    return [next(iter(c["component"])) for c in components]


class TestCards(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GATEWAY_STATE"] = self.tmp.name
        self.spec = grafico.build(strategy(), readings(), TODAY)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_notice_card_shows_metrics_and_a_chart_with_reference_lines(self) -> None:
        notice = {"mandato_id": "m1", "nombre": "SPY en baja", "razones": ["SPY bajó"], "grafico": self.spec}
        result = cards.pending({}, {}, [notice])
        self.assertEqual(ui.validate_view(result.structured_content["a2ui"]), [])
        found = kinds(result)
        self.assertEqual((found.count("Chart"), found.count("Metric")), (1, 3))
        chart = next(c["component"]["Chart"] for c in result.structured_content["a2ui"][0]["surfaceUpdate"]["components"]
                     if "Chart" in c["component"])
        self.assertEqual([s["name"] for s in chart["series"]], ["SPY", "Media de 10 semanas", "Tu precio de compra"])
        self.assertEqual(len({len(s["points"]) for s in chart["series"]}), 1)
        self.assertLessEqual(len(chart["series"][0]["points"]), 61)

    def test_notice_without_chart_or_with_a_broken_one_is_plain(self) -> None:
        for extra in ({}, {"grafico": None}, {"grafico": {"serie": "roto"}}):
            result = cards.pending({}, {}, [{"mandato_id": "m1", "razones": ["SPY bajó"], **extra}])
            self.assertNotIn("Chart", kinds(result))
            self.assertEqual(ui.validate_view(result.structured_content["a2ui"]), [])

    def test_order_card_shows_the_chart_too(self) -> None:
        pid = requests.create("place_order", {"asset": "SPY", "side": "buy", "quantity": 1}, AGENT, "motivo",
                              monto_ars=51000, grafico=self.spec)
        self.assertIn("Chart", kinds(cards.pending({}, requests.pending(), [])))
        self.assertIn(pid, requests.pending())

    async def test_review_shows_the_stored_notice_once(self) -> None:
        fid = mandates.request_signature("p", strategy(dias_semana=[0]), AGENT, None)
        mandate = mandates.resolve_signature(fid, "firmar", None, "tarjeta")
        mandates.add_notice(mandate["mandato_id"], ["SPY bajó"], self.spec)
        gateway = Gateway()
        first = await gateway.own("revisar_pendientes", {}, "claude", None)
        self.assertIn("Chart", kinds(first))
        names = [c["component"]["Text"]["text"]["literalString"] for c in
                 first.structured_content["a2ui"][0]["surfaceUpdate"]["components"] if "Text" in c["component"]]
        self.assertIn("🔔 SPY en baja", names)
        second = await gateway.own("revisar_pendientes", {}, "claude", None)
        self.assertNotIn("Chart", kinds(second))


class Remote:
    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers, self.calls = answers, []

    async def call(self, tool: str, args: dict[str, Any] | None = None, **kw: Any) -> Any:
        self.calls.append((tool, args or {}, kw.get("user")))
        answer = self.answers[tool]
        if isinstance(answer, Exception):
            raise answer
        return answer


class TestAgentSendsTheChart(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GATEWAY_STATE"] = self.tmp.name

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def remotes(self, order: Any, built: Any) -> tuple[Remote, Remote]:
        mandate = {"mandato_id": "m1", "estrategia": strategy(), "huella": "h", "autonoma": False, "usuario": "ana"}
        gateway = Remote({"mandatos_vigentes": {"mandatos": [mandate]}, "get_asset_quote": {}, "get_price_history": {},
                          "get_portfolio": {}, "avisar": {"ok": True},
                          "orden_de_estrategia": {"resultado": "pendiente", "detalle": ""}})
        inversiones = Remote({"datos_necesarios": {"llamadas": []},
                              "evaluar_estrategia": {"dispara": True, "razones": ["r"], "orden": order, "nota": ""},
                              "datos_grafico": {"llamadas": [{"tool": "get_portfolio", "args": {}}]},
                              "armar_grafico": built})
        return gateway, inversiones

    async def test_chart_travels_with_the_notice_and_with_the_order(self) -> None:
        chart = {"titulo": "t"}
        gateway, inversiones = self.remotes(None, {"grafico": chart})
        await loop.evaluate_all("2026-12-14", False, gateway, inversiones)
        sent = next(a for t, a, _ in gateway.calls if t == "avisar")
        self.assertEqual(sent["grafico"], chart)
        self.assertIn(("get_portfolio", {}, "ana"), gateway.calls)
        gateway, inversiones = self.remotes({"asset": "SPY", "side": "buy"}, {"grafico": chart})
        await loop.evaluate_all("2026-12-14", True, gateway, inversiones)
        self.assertEqual(next(a for t, a, _ in gateway.calls if t == "orden_de_estrategia")["grafico"], chart)

    async def test_if_the_chart_fails_the_notice_still_goes(self) -> None:
        gateway, inversiones = self.remotes(None, RuntimeError("sin datos"))
        lines = await loop.evaluate_all("2026-12-14", False, gateway, inversiones)
        sent = next(a for t, a, _ in gateway.calls if t == "avisar")
        self.assertNotIn("grafico", sent)
        self.assertIn("le avisé", lines[0])

    async def test_no_chart_when_the_data_is_not_enough(self) -> None:
        gateway, inversiones = self.remotes(None, {"grafico": None})
        await loop.evaluate_all("2026-12-14", False, gateway, inversiones)
        self.assertNotIn("grafico", next(a for t, a, _ in gateway.calls if t == "avisar"))


if __name__ == "__main__":
    unittest.main()


class TestDemoNotice(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GATEWAY_STATE"] = self.tmp.name
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    async def test_demo_notice_reaches_only_its_user_with_a_chart(self) -> None:
        from mcpeers.gateway import demo

        with mock.patch.object(notify, "_send_photo", mock.AsyncMock()):
            await demo.notice("ana")
        with state.as_user("beto"):
            self.assertEqual(mandates.take_notices(), [])
        with state.as_user("ana"):
            [notice] = mandates.take_notices()
        self.assertEqual(notice["nombre"], demo.NAME)
        self.assertIn("Chart", kinds(cards.pending({}, {}, [notice])))
        self.assertIn("ILUSTRATIVOS", " ".join(notice["razones"]))

    async def test_demo_notice_is_sent_to_telegram_as_a_photo(self) -> None:
        from mcpeers.gateway import demo

        os.environ.update({"TELEGRAM_BOT_TOKEN": "tok", "TELEGRAM_CHAT_ID": "1"})
        with mock.patch.object(notify, "_send_photo", mock.AsyncMock()) as photo:
            await demo.notice(None)
        self.assertEqual(photo.await_args.args[0][:4], b"\x89PNG")
        self.assertIn(demo.NAME, photo.await_args.args[1])
