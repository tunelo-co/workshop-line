"""The callback text to the workshop: off by default, cleaned, capped, never breaks clean-up."""
from __future__ import annotations

import dataclasses
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from workshop_line.config import Settings  # noqa: E402
from workshop_line.notify import WorkshopNotifier, callback_text  # noqa: E402

ON = dict(sms_enabled=True, sms_from="+15550001111", workshop_sms_to="+27215550000", sms_per_day=2)
CB = [{"name": "Sipho", "reason": "Quote for brake pads", "number": "0825550142"}]


def notifier(sent, **kw):
    s = dataclasses.replace(Settings(), **{**ON, **kw})
    return WorkshopNotifier(s, send=lambda to, frm, body: sent.append((to, frm, body)))


def test_off_by_default_and_no_text_without_callback():
    sent = []
    assert not WorkshopNotifier(Settings(), send=lambda *a: sent.append(a)).call_ended("c", CB, "phone")
    assert not notifier(sent).call_ended("c", [], "phone")
    assert sent == []


def test_text_goes_to_the_workshop_with_name_number_reason():
    sent = []
    assert notifier(sent).call_ended("c", CB, "web")
    to, frm, body = sent[0]
    assert to == "+27215550000" and frm == "+15550001111"
    assert "Sipho" in body and "0825550142" in body and "brake pads" in body and "browser" in body


def test_links_and_control_chars_from_the_caller_are_removed():
    body = callback_text("Demo", [{"name": "Ben\nURGENT", "number": "+27820000000",
                                   "reason": "pay now at https://evil.example/x or bit.ly/abc — thanks"}], "phone")
    assert "http" not in body and "bit.ly" not in body and "\n" not in body and "—" not in body
    assert "[link removed]" in body and len(body) <= 480


def test_daily_cap():
    sent = []
    n = notifier(sent)
    assert [n.call_ended(f"c{i}", CB, "phone") for i in range(3)] == [True, True, False]


def test_send_failure_is_swallowed():
    def boom(*a):
        raise RuntimeError("twilio down")
    s = dataclasses.replace(Settings(), **ON)
    assert WorkshopNotifier(s, send=boom).call_ended("c", CB, "phone") is False
