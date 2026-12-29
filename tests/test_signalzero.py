"""Comprehensive Unit & WebSocket E2E Tests for SignalZero (Twilio Voice AI Hackathon)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from signalzero.game_engine import BorealisStationEngine
from signalzero.memory import CallerMemoryStore, hash_caller_id
from signalzero.server import create_app
from signalzero.twilio_protocol import compute_twilio_signature, verify_twilio_signature


class TestSignalZeroCoreAndSecurity(unittest.TestCase):
    def test_twilio_hmac_signature_validation(self) -> None:
        url = "https://signalzero.example.com/twiml/voice"
        params = {"CallSid": "CA123456", "From": "+15551234567", "To": "+15559990000"}
        token = "super_secret_test_token"
        sig = compute_twilio_signature(url, params, token)
        self.assertTrue(verify_twilio_signature(url, params, sig, token))
        self.assertFalse(verify_twilio_signature(url, params, "tampered==", token))

    def test_station_physics_dtmf_and_endings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = CallerMemoryStore(db_path=Path(tmp) / "test.db")
            profile = store.get_or_create_caller("+15550001")
            eng = BorealisStationEngine("CA_TEST_1", profile, real_time_decay=False)

            # Equalizing before cooling causes thermal blowback (-18s O2)
            ok_hot, msg_hot = eng.adjust_cryo_valve("EQUALIZE")
            self.assertFalse(ok_hot)
            self.assertIn("Thermal blowback", msg_hot)
            self.assertLess(eng.state.oxygen_seconds, 240.0)

            # DTMF *3 routes Bus 3 Thermal Core and cools hull below 85C
            eng.handle_dtmf_digit("*")
            reply_bus, _ = eng.handle_dtmf_digit("3")
            self.assertIn("Thermal Core", reply_bus)
            self.assertEqual(eng.state.power_bus, "THERMAL_CORE")

            # Now equalize succeeds
            ok_eq, _ = eng.adjust_cryo_valve("EQUALIZE")
            self.assertTrue(ok_eq)
            self.assertEqual(eng.state.cryo_valve, "EQUALIZED")

            # DTMF 4-7-2-9 unlocks bulkhead automatically on 4th digit
            for d in "4729":
                msg_d, _ = eng.handle_dtmf_digit(d)
            self.assertTrue(eng.state.bulkhead_unlocked)
            self.assertIn("4-7-2-9", msg_d)

            # Trigger EVAC reaches EVAC_SURVIVED
            ok_evac, _ = eng.trigger_evacuation_or_beacon("EVAC")
            self.assertTrue(ok_evac)
            self.assertEqual(eng.state.ending, "EVAC_SURVIVED")

            # O2 depletion ending on separate instance
            eng2 = BorealisStationEngine("CA_TEST_2", profile, real_time_decay=False)
            eng2.tick(elapsed_override_sec=250.0)
            self.assertEqual(eng2.state.ending, "OXYGEN_DEPLETED")

    def test_caller_phone_is_hashed_never_plaintext(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "privacy.db"
            store = CallerMemoryStore(db_path=db)
            raw_phone = "+15558675309"
            store.record_call_completion(
                raw_caller=raw_phone,
                call_sid="CA_PRIV",
                ending="EVAC_SURVIVED",
                remaining_oxygen=112.0,
                last_bus_used="THERMAL_CORE",
                discovered_secret_clue=True,
                interrupt_count=2,
                dtmf_count=6,
                transcript=[{"role": "caller", "text": "Launch pod"}],
            )
            raw_bytes = db.read_bytes()
            self.assertNotIn(raw_phone.encode("utf-8"), raw_bytes)
            self.assertIn(hash_caller_id(raw_phone).encode("utf-8"), raw_bytes)


class TestSignalZeroWebSocketAndTwilioRoutes(unittest.TestCase):
    def test_twiml_conversation_relay_and_media_streams(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(db_path=Path(tmp) / "routes.db", real_time_decay=False)
            client = TestClient(app)

            r_health = client.get("/health")
            self.assertEqual(r_health.status_code, 200)
            self.assertEqual(r_health.json()["status"], "ok")

            r_ui = client.get("/")
            self.assertEqual(r_ui.status_code, 200)
            self.assertIn("SIGNALZERO", r_ui.text)

            r_relay = client.post("/twiml/voice", data={"CallSid": "CA001", "From": "+15551112222"})
            self.assertEqual(r_relay.status_code, 200)
            self.assertIn("<ConversationRelay", r_relay.text)
            self.assertIn('dtmfDetection="true"', r_relay.text)
            self.assertIn('interruptible="true"', r_relay.text)

            r_stream = client.post("/twiml/voice?mode=stream", data={"CallSid": "CA002", "From": "+15551112222"})
            self.assertEqual(r_stream.status_code, 200)
            self.assertIn("<Stream", r_stream.text)

    def test_twiml_signature_enforcement_when_enabled(self) -> None:
        old_val = os.environ.get("TWILIO_VALIDATE_SIGNATURE")
        old_tok = os.environ.get("TWILIO_AUTH_TOKEN")
        old_pub = os.environ.get("PUBLIC_BASE_URL")
        try:
            os.environ["TWILIO_VALIDATE_SIGNATURE"] = "true"
            os.environ["TWILIO_AUTH_TOKEN"] = "test_auth_token_123"
            os.environ["PUBLIC_BASE_URL"] = "https://signalzero.test"
            with tempfile.TemporaryDirectory() as tmp:
                app = create_app(db_path=Path(tmp) / "sig.db", real_time_decay=False)
                client = TestClient(app)
                form = {"CallSid": "CA_SIG", "From": "+15552223333"}
                r_bad = client.post("/twiml/voice", data=form, headers={"X-Twilio-Signature": "bad"})
                self.assertEqual(r_bad.status_code, 403)

                good_sig = compute_twilio_signature("https://signalzero.test/twiml/voice", form, "test_auth_token_123")
                r_ok = client.post("/twiml/voice", data=form, headers={"X-Twilio-Signature": good_sig})
                self.assertEqual(r_ok.status_code, 200)
        finally:
            if old_val is None:
                os.environ.pop("TWILIO_VALIDATE_SIGNATURE", None)
            else:
                os.environ["TWILIO_VALIDATE_SIGNATURE"] = old_val
            if old_tok is None:
                os.environ.pop("TWILIO_AUTH_TOKEN", None)
            else:
                os.environ["TWILIO_AUTH_TOKEN"] = old_tok
            if old_pub is None:
                os.environ.pop("PUBLIC_BASE_URL", None)
            else:
                os.environ["PUBLIC_BASE_URL"] = old_pub

    def test_full_conversation_relay_barge_in_dtmf_and_callback_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(db_path=Path(tmp) / "e2e.db", real_time_decay=False)
            client = TestClient(app)

            def read_until_last(ws) -> str:
                buf = []
                while True:
                    msg = json.loads(ws.receive_text())
                    if msg["type"] == "text":
                        buf.append(msg["token"])
                        if msg.get("last"):
                            return "".join(buf)
                    elif msg["type"] == "end":
                        return "".join(buf)

            # ---- CALL #1: Barge-In + DTMF *3 + Voice Equalize + DTMF 4729 + EVAC_SURVIVED ----
            with client.websocket_connect("/ws/twilio") as ws:
                ws.send_text(json.dumps({
                    "type": "setup",
                    "callSid": "CA_LOOP_1",
                    "from": "+15559998888",
                    "customParameters": {"sendGreetingOverWs": True},
                }))
                greeting1 = read_until_last(ws)
                self.assertIn("Borealis-7", greeting1)

                # Simulate caller interrupting Mara mid-sentence (Twilio `interrupt` event)
                ws.send_text(json.dumps({
                    "type": "interrupt",
                    "utteranceUntilInterrupt": "Thank God the emergency relay caught someone",
                }))
                ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Check telemetry first!"}))
                reply_after_barge = read_until_last(ws)
                self.assertIn("Copy, stopping", reply_after_barge)
                self.assertIn("Sector 4, Sub-level 7, Emergency Seal 2-9", reply_after_barge)

                # Phone keypad *3 -> Thermal Core
                ws.send_text(json.dumps({"type": "dtmf", "digit": "*"}))
                _ = read_until_last(ws)
                ws.send_text(json.dumps({"type": "dtmf", "digit": "3"}))
                dtmf_bus = read_until_last(ws)
                self.assertIn("Thermal Core", dtmf_bus)

                # Voice command -> Equalize cryo valve
                ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Equalize the cryo valve now"}))
                eq_reply = read_until_last(ws)
                self.assertIn("1.0 bar", eq_reply)

                # Phone keypad 4-7-2-9 -> Unlock bulkhead
                for d in "4729":
                    ws.send_text(json.dumps({"type": "dtmf", "digit": d}))
                    last_dtmf = read_until_last(ws)
                self.assertIn("4-7-2-9", last_dtmf)

                # Voice command -> Launch evacuation pod -> EVAC_SURVIVED + `end` frame
                ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Launch pod!"}))
                evac_reply = read_until_last(ws)
                self.assertIn("Evacuation pod launched", evac_reply)
                end_msg = json.loads(ws.receive_text())
                self.assertEqual(end_msg["type"], "end")
                self.assertIn("EVAC_SURVIVED", end_msg["handoffData"])

            # ---- CALL #2 (SAME CALLER): Echo-Loop Callback Memory + Secret 9104 Ending ----
            with client.websocket_connect("/ws/twilio") as ws2:
                ws2.send_text(json.dumps({
                    "type": "setup",
                    "callSid": "CA_LOOP_2",
                    "from": "+15559998888",
                    "customParameters": {"sendGreetingOverWs": True},
                }))
                greeting2 = read_until_last(ws2)
                self.assertIn("loop 1", greeting2.lower())
                self.assertIn("THERMAL_CORE", greeting2)

                # Route Bus 2 (Comms) -> decodes 9-1-0-4, then Bus 3 -> Equalize -> DTMF 9104 -> Launch!
                ws2.send_text(json.dumps({"type": "dtmf", "digit": "*"}))
                _ = read_until_last(ws2)
                ws2.send_text(json.dumps({"type": "dtmf", "digit": "2"}))
                bus2 = read_until_last(ws2)
                self.assertIn("9-1-0-4", bus2)

                ws2.send_text(json.dumps({"type": "dtmf", "digit": "*"}))
                _ = read_until_last(ws2)
                ws2.send_text(json.dumps({"type": "dtmf", "digit": "3"}))
                _ = read_until_last(ws2)

                ws2.send_text(json.dumps({"type": "prompt", "voicePrompt": "Equalize cryo valve"}))
                _ = read_until_last(ws2)

                for d in "9104":
                    ws2.send_text(json.dumps({"type": "dtmf", "digit": d}))
                    secret_msg = read_until_last(ws2)
                self.assertIn("9-1-0-4", secret_msg)

                ws2.send_text(json.dumps({"type": "prompt", "voicePrompt": "Launch pod now"}))
                _ = read_until_last(ws2)
                end2 = json.loads(ws2.receive_text())
                self.assertEqual(end2["type"], "end")
                self.assertIn("BLACKBOX_ECHO_SECRET", end2["handoffData"])

            # Verify mission archive statistics
            arch = client.get("/api/archives").json()
            self.assertEqual(arch["endings"].get("EVAC_SURVIVED"), 1)
            self.assertEqual(arch["endings"].get("BLACKBOX_ECHO_SECRET"), 1)

    def test_media_streams_fallback_websocket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(db_path=Path(tmp) / "ms.db", real_time_decay=False)
            client = TestClient(app)
            with client.websocket_connect("/ws/media-stream") as ws:
                ws.send_text(json.dumps({"event": "start", "start": {"streamSid": "MZ123"}}))
                ws.send_text(json.dumps({"event": "media", "media": {"payload": "AAAA"}}))
                ws.send_text(json.dumps({"event": "stop"}))


if __name__ == "__main__":
    unittest.main()
