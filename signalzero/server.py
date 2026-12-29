"""FastAPI Real-Time Server for SignalZero (Twilio ConversationRelay + Media Streams + Telemetry Hub)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from signalzero.game_engine import BorealisStationEngine
from signalzero.memory import CallerMemoryStore, utc_now
from signalzero.npc_brain import SignalZeroBrain, build_welcome_greeting
from signalzero.twilio_protocol import (
    build_conversation_relay_twiml,
    build_media_streams_twiml,
    http_to_ws_url,
    send_debrief_sms,
    trigger_outbound_call,
    verify_twilio_signature,
)


STATIC_DIR = Path(__file__).parent / "static"


class OutboundCallRequest(BaseModel):
    to_number: str


class TelemetryHub:
    """Broadcasts live station telemetry, transcripts, DTMF, and barge-in events to Web Console viewers."""

    def __init__(self) -> None:
        self.clients: Set[WebSocket] = set()
        self.latest_snapshot: Dict[str, Any] = {
            "event": "idle",
            "message": "Standing by on emergency relay frequency 142.8 MHz...",
        }

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        await ws.send_text(json.dumps(self.latest_snapshot, ensure_ascii=False))

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def broadcast(self, payload: Dict[str, Any]) -> None:
        self.latest_snapshot = payload
        dead: List[WebSocket] = []
        msg = json.dumps(payload, ensure_ascii=False)
        for ws in list(self.clients):
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


def create_app(db_path: Optional[Path] = None, real_time_decay: bool = True) -> FastAPI:
    app = FastAPI(
        title="SignalZero — Voice-First Telephone Crisis NPC",
        version="0.1.0",
    )
    store = CallerMemoryStore(db_path=db_path)
    hub = TelemetryHub()
    active_sessions: Dict[str, Dict[str, Any]] = {}

    app.state.store = store
    app.state.hub = hub
    app.state.active_sessions = active_sessions

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        html_path = STATIC_DIR / "index.html"
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    @app.get("/health")
    async def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "service": "signalzero-voice-npc",
            "active_calls": len(active_sessions),
            "llm_mode": "live_streaming" if os.environ.get("LLM_API_KEY") else "offline_deterministic",
            "twilio_outbound_ready": bool(
                os.environ.get("TWILIO_ACCOUNT_SID")
                and os.environ.get("TWILIO_AUTH_TOKEN")
                and os.environ.get("TWILIO_PHONE_NUMBER")
            ),
        }

    @app.get("/api/archives")
    async def get_archives() -> Dict[str, Any]:
        return {
            "active_calls": len(active_sessions),
            "endings": store.ending_stats(),
            "recent": store.recent_archives(limit=12),
        }

    @app.post("/twiml/voice")
    async def twiml_voice(request: Request) -> Response:
        form_data = dict(await request.form())
        str_params = {k: str(v) for k, v in form_data.items()}

        if os.environ.get("TWILIO_VALIDATE_SIGNATURE", "false").lower() == "true":
            sig = request.headers.get("X-Twilio-Signature", "")
            token = os.environ.get("TWILIO_AUTH_TOKEN", "")
            public_url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
            target_url = f"{public_url}{request.url.path}" if public_url else str(request.url)
            if not verify_twilio_signature(target_url, str_params, sig, token):
                raise HTTPException(status_code=403, detail="Invalid X-Twilio-Signature")

        caller = str_params.get("From", "anonymous")
        call_sid = str_params.get("CallSid", "CA_PREVIEW")
        profile = store.get_or_create_caller(caller)
        preview_engine = BorealisStationEngine(call_sid=call_sid, caller_profile=profile, real_time_decay=real_time_decay)
        greeting = build_welcome_greeting(preview_engine)

        base_url = os.environ.get("PUBLIC_BASE_URL") or str(request.base_url).rstrip("/")
        mode = request.query_params.get("mode", "relay").lower()
        if mode == "stream":
            ws_url = http_to_ws_url(base_url, "/ws/media-stream")
            xml = build_media_streams_twiml(ws_url, greeting)
        else:
            ws_url = http_to_ws_url(base_url, "/ws/twilio")
            xml = build_conversation_relay_twiml(ws_url=ws_url, welcome_greeting=greeting)

        return Response(content=xml, media_type="application/xml")

    @app.post("/api/calls/trigger")
    async def api_trigger_outbound(req: OutboundCallRequest, request: Request) -> JSONResponse:
        base_url = (os.environ.get("PUBLIC_BASE_URL") or str(request.base_url)).rstrip("/")
        twiml_url = f"{base_url}/twiml/voice"
        try:
            call = await trigger_outbound_call(to_number=req.to_number.strip(), twiml_url=twiml_url)
            return JSONResponse({"status": "initiated", "call_sid": call.get("sid"), "to": req.to_number})
        except RuntimeError as exc:
            return JSONResponse(
                {
                    "status": "demo_mode",
                    "detail": str(exc),
                    "hint": "Use the built-in Browser Voice & DTMF Simulator on this page, or set TWILIO_* env vars to place live PSTN calls.",
                },
                status_code=200,
            )

    @app.websocket("/ws/telemetry")
    async def ws_telemetry(ws: WebSocket) -> None:
        await hub.connect(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            hub.disconnect(ws)

    @app.websocket("/ws/twilio")
    async def ws_conversation_relay(ws: WebSocket) -> None:
        """Full Twilio ConversationRelay WebSocket protocol handler (`setup`, `prompt`, `interrupt`, `dtmf`, `error`)."""
        await ws.accept()
        call_sid = f"SIM_{int(asyncio.get_event_loop().time() * 1000)}"
        raw_caller = "anonymous"
        engine: Optional[BorealisStationEngine] = None
        brain: Optional[SignalZeroBrain] = None
        transcript: List[Dict[str, Any]] = []
        active_task: Optional[asyncio.Task] = None
        cancel_event = asyncio.Event()

        async def emit_telemetry(event_type: str, extra: Optional[Dict[str, Any]] = None) -> None:
            if engine is None:
                return
            payload: Dict[str, Any] = {
                "event": event_type,
                "timestamp": utc_now(),
                "telemetry": engine.state.to_telemetry(),
                "caller": engine.caller_profile.to_dict(),
                "transcript": transcript[-16:],
            }
            if extra:
                payload.update(extra)
            await hub.broadcast(payload)

        async def cancel_active_stream() -> None:
            nonlocal active_task
            if active_task and not active_task.done():
                cancel_event.set()
                try:
                    await asyncio.wait_for(active_task, timeout=1.0)
                except Exception:
                    active_task.cancel()
            active_task = None

        async def run_prompt_stream(voice_prompt: str) -> None:
            assert engine is not None and brain is not None
            reply_buf: List[str] = []
            tools_used: List[str] = []
            async for token, is_last, tools in brain.stream_turn(voice_prompt, cancel_event):
                if cancel_event.is_set():
                    break
                if tools:
                    tools_used = tools
                reply_buf.append(token)
                await ws.send_text(json.dumps({"type": "text", "token": token, "last": is_last}, ensure_ascii=False))
            if not cancel_event.is_set():
                full_reply = "".join(reply_buf).strip()
                transcript.append({"role": "npc", "text": full_reply, "tools": tools_used, "ts": utc_now()})
                await emit_telemetry("npc_reply", {"tools": tools_used})
                if engine.state.ending != "IN_PROGRESS":
                    await ws.send_text(json.dumps({"type": "end", "handoffData": json.dumps({"ending": engine.state.ending})}))

        try:
            while True:
                raw_msg = await ws.receive_text()
                msg = json.loads(raw_msg)
                mtype = msg.get("type", "")

                if mtype == "setup":
                    call_sid = str(msg.get("callSid") or call_sid)
                    raw_caller = str(msg.get("from") or "anonymous")
                    profile = store.get_or_create_caller(raw_caller)
                    engine = BorealisStationEngine(
                        call_sid=call_sid,
                        caller_profile=profile,
                        real_time_decay=real_time_decay,
                    )
                    brain = SignalZeroBrain(engine=engine)
                    active_sessions[call_sid] = {"caller_hash": profile.caller_hash, "started_at": utc_now()}
                    greeting = build_welcome_greeting(engine)
                    transcript.append({"role": "npc", "text": greeting, "tools": [], "ts": utc_now()})
                    # Browser simulator requests greeting over WS; real Twilio already played welcomeGreeting from TwiML
                    if msg.get("customParameters", {}).get("sendGreetingOverWs"):
                        await ws.send_text(json.dumps({"type": "text", "token": greeting, "last": True}, ensure_ascii=False))
                    await emit_telemetry("call_setup")

                elif mtype == "prompt":
                    if engine is None or brain is None:
                        profile = store.get_or_create_caller(raw_caller)
                        engine = BorealisStationEngine(call_sid=call_sid, caller_profile=profile, real_time_decay=real_time_decay)
                        brain = SignalZeroBrain(engine=engine)
                    await cancel_active_stream()
                    cancel_event = asyncio.Event()
                    voice_prompt = str(msg.get("voicePrompt", "")).strip()
                    if not voice_prompt:
                        continue
                    transcript.append({"role": "caller", "text": voice_prompt, "ts": utc_now()})
                    await emit_telemetry("caller_prompt")
                    active_task = asyncio.create_task(run_prompt_stream(voice_prompt))

                elif mtype == "interrupt":
                    await cancel_active_stream()
                    if engine is not None and brain is not None:
                        frag = str(msg.get("utteranceUntilInterrupt", ""))
                        brain.record_barge_in(frag)
                        transcript.append({"role": "system", "text": f"[BARGE-IN] Interrupted after: {frag[:80]}", "ts": utc_now()})
                        await emit_telemetry("barge_in", {"utteranceUntilInterrupt": frag})

                elif mtype == "dtmf":
                    await cancel_active_stream()
                    if engine is not None:
                        digit = str(msg.get("digit", ""))
                        reply_text, _ = engine.handle_dtmf_digit(digit)
                        transcript.append({"role": "dtmf", "text": f"KEYPAD [{digit}] -> {reply_text}", "ts": utc_now()})
                        await ws.send_text(json.dumps({"type": "text", "token": reply_text, "last": True}, ensure_ascii=False))
                        await emit_telemetry("dtmf_input", {"digit": digit})
                        if engine.state.ending != "IN_PROGRESS":
                            await ws.send_text(json.dumps({"type": "end", "handoffData": json.dumps({"ending": engine.state.ending})}))

                elif mtype == "error":
                    desc = str(msg.get("description", "unknown relay error"))
                    transcript.append({"role": "system", "text": f"[RELAY ERROR] {desc}", "ts": utc_now()})
                    await emit_telemetry("relay_error", {"description": desc})

        except WebSocketDisconnect:
            pass
        finally:
            await cancel_active_stream()
            active_sessions.pop(call_sid, None)
            if engine is not None:
                engine.tick()
                final_ending = engine.state.ending
                if final_ending == "IN_PROGRESS":
                    final_ending = "SIGNAL_BEACON_ONLY" if engine.state.beacon_transmitted else "CALL_DROPPED"
                updated = store.record_call_completion(
                    raw_caller=raw_caller,
                    call_sid=call_sid,
                    ending=final_ending,
                    remaining_oxygen=engine.state.oxygen_seconds,
                    last_bus_used=engine.state.power_bus,
                    discovered_secret_clue="BLACKBOX_9104_HINT" in engine.state.discovered_clues,
                    interrupt_count=engine.state.interrupt_count,
                    dtmf_count=engine.state.dtmf_count,
                    transcript=transcript,
                )
                await emit_telemetry("call_ended", {"final_ending": final_ending, "caller": updated.to_dict()})
                if (
                    os.environ.get("TWILIO_SEND_SMS_DEBRIEF", "false").lower() == "true"
                    and raw_caller.startswith("+")
                ):
                    try:
                        await send_debrief_sms(
                            raw_caller,
                            f"[SIGNALZERO DEBRIEF] Loop #{updated.call_count} | Ending: {final_ending} | "
                            f"O2 Left: {engine.state.oxygen_seconds:.0f}s | Endings Unlocked: {len(updated.endings_unlocked)}/4. "
                            "Dial back to trigger Echo-Loop continuity.",
                        )
                    except Exception:
                        pass

    @app.websocket("/ws/media-stream")
    async def ws_media_stream(ws: WebSocket) -> None:
        """Fallback Twilio Media Streams WS handler (compatible with raw Twilio trial accounts)."""
        await ws.accept()
        stream_sid = ""
        packets = 0
        try:
            while True:
                data = json.loads(await ws.receive_text())
                ev = data.get("event", "")
                if ev == "start":
                    stream_sid = data.get("start", {}).get("streamSid", "")
                    await hub.broadcast({"event": "media_stream_start", "stream_sid": stream_sid, "timestamp": utc_now()})
                elif ev == "media":
                    packets += 1
                    if packets % 50 == 0:
                        await hub.broadcast({"event": "media_stream_heartbeat", "stream_sid": stream_sid, "packets": packets})
                elif ev == "stop":
                    await hub.broadcast({"event": "media_stream_stop", "stream_sid": stream_sid, "packets": packets})
                    break
        except WebSocketDisconnect:
            pass

    return app


app = create_app()
