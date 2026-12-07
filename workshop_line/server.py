"""Twilio ConversationRelay front end.

POST /twiml  : Twilio's voice webhook. Checks the Twilio signature, answers with TwiML that
               connects the call to our WebSocket.
WS   /relay  : ConversationRelay. Twilio sends the caller's words as text; we send back text to speak.
"""
from __future__ import annotations

import asyncio
import json
import logging
from xml.sax.saxutils import quoteattr

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from twilio.request_validator import RequestValidator

from .agent import Agent, MonthlyBudget
from .booking import GarageManagerBooking
from .config import Settings

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("workshop_line")

settings = Settings()
budget = MonthlyBudget(settings.monthly_cost_cap_usd)
app = FastAPI()
_validator = RequestValidator(settings.twilio_auth_token) if settings.twilio_auth_token else None


def _signed(url: str, params: dict, signature: str) -> bool:
    if not settings.validate_twilio:
        return True
    if _validator is None or not signature:
        return False
    return _validator.validate(url, params, signature)


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/twiml")
async def twiml(request: Request) -> Response:
    form = dict(await request.form())
    url = f"https://{settings.public_host}/twiml"
    if not _signed(url, form, request.headers.get("x-twilio-signature", "")):
        return Response(status_code=403)
    ws_url = f"wss://{settings.public_host}/relay"
    greeting = Agent.greeting_for(settings.workshop_name)
    body = (
        '<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
        f"<ConversationRelay url={quoteattr(ws_url)} welcomeGreeting={quoteattr(greeting)} "
        'language="en-ZA" ttsLanguage="en-US" transcriptionLanguage="en-ZA" interruptible="speech" />'
        "</Connect></Response>"
    )
    return Response(content=body, media_type="text/xml")


@app.websocket("/relay")
async def relay(ws: WebSocket) -> None:
    sig = ws.headers.get("x-twilio-signature", "")
    ok = any(_signed(f"{scheme}://{settings.public_host}/relay", {}, sig) for scheme in ("wss", "https"))
    if not ok:
        await ws.close(code=1008)
        return
    await ws.accept()
    agent: Agent | None = None
    loop = asyncio.get_running_loop()
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            kind = msg.get("type")
            if kind == "setup":
                agent = Agent(settings, GarageManagerBooking(settings.gm_base, settings.booking_slug), budget,
                              call_id=msg.get("callSid", ""), caller_number=msg.get("from", ""))
                log.info(json.dumps({"event": "call_start", "call": agent.state.call_id}))
            elif kind == "prompt" and agent is not None and msg.get("last", True):
                # Sentences stream out as the model writes them; a queue keeps them in order.
                q: asyncio.Queue = asyncio.Queue()

                def on_text(chunk: str) -> None:
                    loop.call_soon_threadsafe(q.put_nowait, chunk)

                async def pump() -> None:
                    while (chunk := await q.get()) is not None:
                        await ws.send_text(json.dumps({"type": "text", "token": chunk, "last": False}))

                sender = asyncio.create_task(pump())
                turn = await loop.run_in_executor(None, agent.handle, msg.get("voicePrompt", ""), on_text)
                loop.call_soon_threadsafe(q.put_nowait, None)
                await sender
                if turn.streamed:
                    await ws.send_text(json.dumps({"type": "text", "token": "", "last": True}))
                elif turn.say:
                    await ws.send_text(json.dumps({"type": "text", "token": turn.say, "last": True}))
                if turn.end:
                    await asyncio.sleep(0.5)
                    await ws.send_text(json.dumps({"type": "end", "handoffData": json.dumps(
                        {"bookings": len(agent.state.bookings), "callbacks": len(agent.state.callbacks)})}))
            elif kind == "interrupt" and agent is not None:
                agent.note_interrupt(msg.get("utteranceUntilInterrupt", ""))
            elif kind == "error":
                log.warning(json.dumps({"event": "relay_error", "description": msg.get("description")}))
    except WebSocketDisconnect:
        pass
    finally:
        if agent is not None:
            log.info(json.dumps({"event": "call_end", "call": agent.state.call_id,
                                 "turns": agent.caller_turns, "bookings": len(agent.state.bookings),
                                 "callbacks": len(agent.state.callbacks), "cost_usd": round(agent.cost_usd, 5)}))
