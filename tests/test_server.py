"""The Twilio front end: signature checks and the TwiML it returns. No model or Twilio calls."""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TOKEN = "not-a-real-token-for-tests-only"
HOST = "example.test"


@pytest.fixture()
def client():
    os.environ.update(TWILIO_AUTH_TOKEN=TOKEN, PUBLIC_HOST=HOST, VALIDATE_TWILIO="1",
                      GM_BOOKING_SLUG="demo", ANTHROPIC_API_KEY="test")
    import workshop_line.server as server
    importlib.reload(server)
    return TestClient(server.app)


def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_twiml_refuses_unsigned(client):
    assert client.post("/twiml", data={"CallSid": "CA1"}).status_code == 403


def test_twiml_refuses_bad_signature(client):
    r = client.post("/twiml", data={"CallSid": "CA1"}, headers={"X-Twilio-Signature": "nope"})
    assert r.status_code == 403


def test_twiml_signed_returns_conversation_relay(client):
    params = {"CallSid": "CA1", "From": "+27820000000"}
    sig = RequestValidator(TOKEN).compute_signature(f"https://{HOST}/twiml", params)
    r = client.post("/twiml", data=params, headers={"X-Twilio-Signature": sig})
    assert r.status_code == 200
    assert "<ConversationRelay" in r.text and f'url="wss://{HOST}/relay"' in r.text


def test_relay_refuses_unsigned_socket(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/relay") as ws:
            ws.receive_text()
