from __future__ import annotations

import os
import tempfile
import time
import unittest
from typing import Any
from unittest import mock

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from mcpeers.gateway import audit, auth, iol_link, mandates, requests, state, web
from mcpeers.gateway.upstream import Pool

STRATEGY = {"nombre": "SPY", "activo": "SPY", "mercado": "BCBA", "lado": "buy", "dia_semana": 0,
            "condiciones": [], "monto": {"tipo": "cantidad", "valor": 1},
            "mandato": {"activos": ["SPY"], "tope_orden_ars": 150000, "tope_diario_ars": 300000, "solo_limite": True,
                        "vence": "2099-03-31", "autonoma": True}, "supuestos": []}


class TestUsers(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GATEWAY_STATE"] = self.tmp.name
        os.environ.pop("GATEWAY_SECRET_KEY", None)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def sign(self, user: str) -> dict[str, Any]:
        fid = mandates.request_signature("pedido", STRATEGY, "agente", user)
        with state.as_user(user):
            record = mandates.pending_signatures()[fid]
            return mandates.resolve_signature(fid, "firmar", record["codigo"], "tarjeta") or {}

    def test_username_validation(self) -> None:
        self.assertEqual(state.clean_username("  Ana_01 "), "ana_01")
        for bad in ("", "ab", "../x", "a b", "x" * 33, "-ana"):
            self.assertIsNone(state.clean_username(bad))
        with self.assertRaises(ValueError):
            state.user_folder("../etc")

    def test_tokens_are_separate_per_user(self) -> None:
        iol_link._save_tokens("ana", {"access_token": "A"})
        iol_link._save_tokens("beto", {"access_token": "B"})
        self.assertEqual(iol_link._load_tokens("ana")["access_token"], "A")
        self.assertEqual(iol_link._load_tokens("beto")["access_token"], "B")
        self.assertEqual(iol_link.linked_users(), ["ana", "beto"])
        iol_link.unlink("ana")
        self.assertFalse(iol_link.linked("ana"))
        self.assertTrue(iol_link.linked("beto"))
        self.assertFalse(iol_link.linked(None))

    def test_tokens_are_encrypted_when_key_is_set(self) -> None:
        os.environ["GATEWAY_SECRET_KEY"] = "ab" * 32
        iol_link._save_tokens("ana", {"access_token": "SECRETO"})
        raw = (state.user_folder("ana") / iol_link.TOKENS).read_bytes()
        self.assertNotIn(b"SECRETO", raw)
        self.assertEqual(iol_link._load_tokens("ana")["access_token"], "SECRETO")

    def test_mandates_and_signatures_are_scoped(self) -> None:
        fid = mandates.request_signature("p", STRATEGY, "agente", "ana")
        with state.as_user("beto"):
            self.assertEqual(mandates.pending_signatures(), {})
            with self.assertRaises(KeyError):
                mandates.resolve_signature(fid, "firmar", None, "tarjeta")
        with state.as_user("ana"):
            self.assertIn(fid, mandates.pending_signatures())
        mine, theirs = self.sign("ana"), self.sign("beto")
        self.assertEqual((mine["usuario"], theirs["usuario"]), ("ana", "beto"))
        with state.as_user("ana"):
            self.assertEqual(list(mandates.all_()), [mine["mandato_id"]])
            self.assertEqual(mandates.pause([theirs["mandato_id"]]), [])
            self.assertEqual(mandates.pause([mine["mandato_id"]]), [mine["mandato_id"]])
        self.assertEqual(len(mandates.active(state.now().date())), 1)

    def test_agent_sees_every_mandate_with_its_owner(self) -> None:
        self.sign("ana")
        self.sign("beto")
        owners = sorted(m["usuario"] for m in mandates.active(state.now().date()))
        self.assertEqual(owners, ["ana", "beto"])

    def test_notices_go_to_the_owner(self) -> None:
        mine = self.sign("ana")
        mandates.add_notice(mine["mandato_id"], ["razón"])
        with state.as_user("beto"):
            self.assertEqual(mandates.take_notices(), [])
        with state.as_user("ana"):
            self.assertEqual(len(mandates.take_notices()), 1)

    def test_requests_are_scoped_and_not_shared(self) -> None:
        with state.as_user("ana"):
            pid = requests.create("place_order", {"asset": "SPY"}, "claude", "motivo")
        with state.as_user("beto"):
            self.assertEqual(requests.pending(), {})
            self.assertNotEqual(requests.create("place_order", {"asset": "SPY"}, "claude", "motivo"), pid)
            with self.assertRaises(KeyError):
                requests.resolve(pid, "aprobar", None, "tarjeta")
        with state.as_user("ana"):
            self.assertIn(pid, requests.pending())

    def test_audit_records_user_and_filters_daily_totals(self) -> None:
        with state.as_user("ana"):
            entry = audit.record("ejecutada", tool="place_order", monto_ars=100)
        self.assertEqual(entry["usuario"], "ana")
        day = state.now().date()
        with state.as_user("ana"):
            self.assertEqual(len(audit.orders_today(day)), 1)
        with state.as_user("beto"):
            self.assertEqual(audit.orders_today(day), [])
        self.assertEqual(len(audit.orders_today(day)), 1)
        self.assertTrue(audit.verify()["integro"])


class FakeUpstream:
    target, kind, is_live = "sandbox", "sandbox", True

    def __init__(self, target: str | None = None, username: str | None = None) -> None:
        self.username = username

    async def run(self) -> None:
        return None


class TestPool(unittest.TestCase):
    def test_one_upstream_per_user_and_none_without_user(self) -> None:
        pool = Pool(FakeUpstream())
        pool.tg = mock.Mock()
        with mock.patch("mcpeers.gateway.upstream.Upstream", FakeUpstream):
            with self.assertRaises(iol_link.NotLinked):
                pool.current()
            with state.as_user("ana"):
                a1, a2 = pool.current(), pool.current()
            with state.as_user("beto"):
                b = pool.current()
        self.assertIs(a1, a2)
        self.assertIsNot(a1, b)
        self.assertEqual((a1.username, b.username), ("ana", "beto"))


class TestUsernamePage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["GATEWAY_STATE"] = self.tmp.name
        os.environ["GATEWAY_PUBLIC_URL"] = "https://gw.example"
        state.write(auth.PENDING, {"f1": {"client_id": "c", "params": {}, "created": time.time()}})
        self.http = TestClient(Starlette(routes=[
            Route("/oauth/usuario", auth.GatewayAuth().username, methods=["GET", "POST"]),
            Route(web.STYLES_PATH, web.stylesheet), Route(web.LOGO_PATH, web.logo)]), follow_redirects=False)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_form_requires_a_live_flow(self) -> None:
        self.assertEqual(self.http.get("/oauth/usuario?flow=nope").status_code, 400)
        self.assertIn("Elegí tu usuario", self.http.get("/oauth/usuario?flow=f1").text)

    def test_invalid_username_is_rejected(self) -> None:
        self.assertEqual(self.http.post("/oauth/usuario", data={"flow": "f1", "username": "a b"}).status_code, 400)

    def test_valid_username_goes_to_iol_login(self) -> None:
        async def fake(flow: str, username: str) -> str:
            return f"https://iol.example/auth?state={flow}&u={username}"

        with mock.patch.object(iol_link, "authorize_url", fake):
            r = self.http.post("/oauth/usuario", data={"flow": "f1", "username": "Ana"})
        self.assertEqual((r.status_code, r.headers["location"]), (303, "https://iol.example/auth?state=f1&u=ana"))

    def test_page_links_the_stylesheet_and_it_is_served(self) -> None:
        page = self.http.get("/oauth/usuario?flow=f1").text
        self.assertIn(f'href="{web.STYLES_PATH}"', page)
        css = self.http.get(web.STYLES_PATH)
        self.assertEqual(css.headers["content-type"].split(";")[0], "text/css")
        self.assertIn("#6439ff", css.text)

    def test_logo_is_served_from_the_gateway(self) -> None:
        self.assertIn(f'src="{web.LOGO_PATH}"', self.http.get("/oauth/usuario?flow=f1").text)
        logo = self.http.get(web.LOGO_PATH)
        self.assertEqual(logo.headers["content-type"].split(";")[0], "image/svg+xml")
        self.assertIn(b"<svg", logo.content)

    def test_user_input_is_escaped(self) -> None:
        r = self.http.post("/oauth/usuario", data={"flow": "f1", "username": '"><script>alert(1)</script>'})
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("<script>", r.text)
        self.assertIn("&lt;script&gt;", r.text)

    def test_taken_username_is_rejected(self) -> None:
        iol_link._save_tokens("ana", {"access_token": "A"})
        r = self.http.post("/oauth/usuario", data={"flow": "f1", "username": "ana"})
        self.assertEqual(r.status_code, 409)


if __name__ == "__main__":
    unittest.main()
