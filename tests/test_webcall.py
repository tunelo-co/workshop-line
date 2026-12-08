"""Browser calling: the code gate, the caps, the token's reach, and no phone number for web callers."""
from __future__ import annotations

import base64
import dataclasses
import importlib
import json
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from workshop_line.config import Settings  # noqa: E402
from workshop_line.fake_backend import FakeBooking  # noqa: E402
from workshop_line.tools import CallState, ToolRunner  # noqa: E402
from workshop_line.webcall import WebCallGate, mint_token  # noqa: E402

import datetime as dt  # noqa: E402

ON = dict(twilio_account_sid="AC" + "0" * 32, twilio_api_key_sid="SK" + "0" * 32,
          twilio_api_key_secret="not-a-real-secret", twiml_app_sid="AP" + "0" * 32,
          web_call_code="judge-code", web_calls_per_day=3)


def settings(**kw):
    return dataclasses.replace(Settings(), **{**ON, **kw})


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def test_off_until_every_value_is_set():
    assert WebCallGate(settings(twiml_app_sid="")).check("judge-code", "1.1.1.1") == (False, "off")


def test_wrong_code_then_lockout_even_for_right_code():
    g = WebCallGate(settings(), Clock())
    for _ in range(5):
        assert g.check("guess", "1.1.1.1") == (False, "wrong")
    assert g.check("judge-code", "1.1.1.1") == (False, "locked")
    assert g.check("judge-code", "2.2.2.2")[0]


def test_lockout_lifts_after_an_hour():
    c = Clock()
    g = WebCallGate(settings(), c)
    for _ in range(5):
        g.check("guess", "1.1.1.1")
    c.t += 3601
    assert g.check("judge-code", "1.1.1.1")[0]


def test_daily_cap_across_everyone():
    g = WebCallGate(settings(), Clock())
    assert [g.check("judge-code", f"9.9.9.{i}")[0] for i in range(4)] == [True, True, True, False]
    assert g.check("judge-code", "8.8.8.8") == (False, "day")


def test_per_ip_cap():
    g = WebCallGate(settings(web_calls_per_day=100), Clock())
    assert [g.check("judge-code", "1.1.1.1")[0] for _ in range(7)] == [True] * 6 + [False]


def _claims(jwt: str) -> dict:
    body = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def test_token_can_only_call_out_through_our_app_and_expires():
    c = _claims(mint_token(settings()))
    voice = c["grants"]["voice"]
    assert voice["outgoing"]["application_sid"] == ON["twiml_app_sid"]
    assert "incoming" not in voice or not voice["incoming"].get("allow")
    assert c["exp"] - c["iat"] <= 600 if "iat" in c else c["exp"] - c["nbf"] <= 600
    assert c["grants"]["identity"].startswith("web-")


def test_browser_callback_needs_a_number_and_phone_call_ignores_a_typed_one():
    web = ToolRunner(FakeBooking(dt.date(2026, 12, 8)), CallState("w", caller_number=""))
    out, err = web.run("request_callback", {"reason": "price"})
    assert err and not web.state.callbacks
    assert web.run("request_callback", {"reason": "price", "callback_number": "12"})[1]
    assert not web.run("request_callback", {"reason": "price", "callback_number": "082 555 0142"})[1]
    assert web.state.callbacks[0]["number"] == "0825550142"

    phone = ToolRunner(FakeBooking(dt.date(2026, 12, 8)), CallState("p", caller_number="+27820000000"))
    phone.run("request_callback", {"reason": "quote", "callback_number": "0831234567"})
    assert phone.state.callbacks[0]["number"] == "+27820000000"


@pytest.fixture()
def client():
    os.environ.update(TWILIO_AUTH_TOKEN="not-a-real-token-for-tests-only", PUBLIC_HOST="example.test",
                      GM_BOOKING_SLUG="demo", ANTHROPIC_API_KEY="test", TWILIO_ACCOUNT_SID=ON["twilio_account_sid"],
                      TWILIO_API_KEY_SID=ON["twilio_api_key_sid"], TWILIO_API_KEY_SECRET="not-a-real-secret",
                      TWIML_APP_SID=ON["twiml_app_sid"], WEB_CALL_CODE="judge-code")
    import workshop_line.server as server
    importlib.reload(server)
    yield TestClient(server.app)
    for k in ("TWILIO_ACCOUNT_SID", "TWILIO_API_KEY_SID", "TWILIO_API_KEY_SECRET", "TWIML_APP_SID", "WEB_CALL_CODE"):
        os.environ.pop(k, None)


def test_page_served_with_locked_down_headers(client):
    r = client.get("/call")
    assert r.status_code == 200 and "Call the workshop" in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert 'integrity="sha256-' in r.text
    assert "—" not in r.text and client.get("/static/call.js").status_code == 200


def test_token_endpoint(client):
    assert client.post("/call/token", json={"code": "nope"}).status_code == 403
    assert client.post("/call/token", content=b"not json").status_code == 403
    r = client.post("/call/token", json={"code": "judge-code"})
    assert r.status_code == 200 and r.json()["token"].count(".") == 2
    assert r.headers["cache-control"] == "no-store"


def test_total_wrong_code_cap_holds_across_addresses():
    g = WebCallGate(settings(), Clock())
    for i in range(100):
        g.check("guess", f"10.0.{i // 250}.{i % 250}")
    assert g.check("judge-code", "172.16.0.1") == (False, "locked")


def test_faked_forwarded_for_does_not_dodge_the_lockout(client):
    for i in range(5):
        r = client.post("/call/token", json={"code": "guess"},
                        headers={"X-Forwarded-For": f"6.6.6.{i}, 203.0.113.9"})
        assert r.status_code == 403
    r = client.post("/call/token", json={"code": "judge-code"},
                    headers={"X-Forwarded-For": "7.7.7.7, 203.0.113.9"})
    assert r.status_code == 429 and r.json()["reason"] == "locked"
