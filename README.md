# SignalZero — Station Borealis-7 Live Telephone Crisis NPC

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue.svg)](pyproject.toml)
[![CI](https://github.com/mhc313/signalzero-voice-npc/actions/workflows/ci.yml/badge.svg)](https://github.com/mhc313/signalzero-voice-npc/actions/workflows/ci.yml)
[![Twilio Voice AI Hackathon](https://img.shields.io/badge/Twilio_Voice_AI_Hackathon-Track_2_Voice--First_NPC-F22F46.svg)](https://twilio.devpost.com/)

> **Pick up the phone. You have 240 seconds of oxygen to talk Dr. Mara Chen out of Antarctic Sub-Glacial Station Borealis-7 — using your voice, real-time barge-in interruptions, and your actual phone keypad (`*1`/`*2`/`*3`, `4729#`, `9104#`). And if you hang up and call back, she remembers your last timeline.**

Built for the **Twilio Voice AI Hackathon — Track 2: The Voice-First NPC**.

---

## Why SignalZero Is Built for Voice & Telephony (Not a Wrapped Chatbot)

1. **Real-Time Barge-In Interruption Handling:** Powered by **Twilio ConversationRelay** (`interruptible="true"`). When you shout *"Wait—don't touch the valve, check hull temperature first!"*, SignalZero cancels the active LLM token stream immediately, captures Twilio's `utteranceUntilInterrupt` into conversation history, and Dr. Mara Chen pivots naturally in character.
2. **Tactile Phone Keypad (Real Twilio DTMF `dtmfDetection="true"`):** Your phone keypad is the station's physical emergency console:
   - Press **`*1`** (Life Support: slows O2 burn 60%), **`*2`** (Comms Array: boosts signal to 94% & decodes hidden Echo-Loop log `9-1-0-4`), or **`*3`** (Thermal Core: cools hull below 85°C to prevent cryo blowback).
   - Press **`0`** for an instant radio telemetry ping.
   - Punch **`4-7-2-9`** (Evac Override) or **`9-1-0-4`** (Secret Black-Box Vault Override) directly on your keypad to disengage the bulkhead lock.
3. **Echo-Loop Persistent Callback Memory (SQLite, Privacy-Hashed):** Callers are identified via salted SHA-256 hashes (zero plain-text phone numbers stored). Dial back a second time and Mara immediately recognizes the recurring relay frequency, references the power bus and outcome from Loop #1, and unlocks the hidden **Black-Box Secret Ending** (`4` distinct endings total: `EVAC_SURVIVED`, `BLACKBOX_ECHO_SECRET`, `SIGNAL_BEACON_ONLY`, `OXYGEN_DEPLETED`).
4. **Live Companion Mission Telemetry Console (`/`):** Open the web dashboard while calling on your phone to watch Station Borealis-7's real-time oxygen bar, hull temperature, active power bus, barge-in flashes, and live transcript push over `/ws/telemetry` — OR test the exact same `/ws/twilio` ConversationRelay wire protocol directly in the browser with mic/TTS + clickable DTMF keypad.
5. **Production-Grade Twilio Security & Dual-Protocol Support:**
   - Official `X-Twilio-Signature` HMAC-SHA1 verification (`TWILIO_VALIDATE_SIGNATURE=true`)
   - **ConversationRelay** (`POST /twiml/voice` → `WS /ws/twilio`) + **Media Streams** fallback (`POST /twiml/voice?mode=stream` → `WS /ws/media-stream`)
   - **Outbound Distress Call Trigger** (`POST /api/calls/trigger`) + optional post-call **Twilio SMS Mission Debrief** (`TWILIO_SEND_SMS_DEBRIEF=true`).

---

## Architecture

```mermaid
flowchart LR
    Phone["Caller Phone (Voice + DTMF Keypad)"] <--> Twilio["Twilio Programmable Voice + ConversationRelay"]
    Twilio -- "POST /twiml/voice (HMAC-SHA1)" --> FastAPI["SignalZero FastAPI Server"]
    Twilio <== "WS /ws/twilio (setup, prompt, interrupt, dtmf -> streamed text)" ==> FastAPI
    FastAPI --> Engine["Borealis-7 Deterministic Physics & Crisis State Engine"]
    FastAPI --> Brain["Streaming NPC Brain (OpenAI/Gemini/ModelScope SSE + Offline Fallback)"]
    FastAPI --> SQLite["SQLite Echo-Loop Memory (Salted SHA-256 Caller Hash)"]
    FastAPI -- "WS /ws/telemetry" --> UI["Live Borealis-7 Telemetry & Browser Simulator UI"]
    FastAPI -. "Optional Post-Call SMS Debrief & Outbound Trigger" .-> Twilio
```

---

## Quickstart (Run Locally in 30 Seconds — Zero API Keys Required)

```bash
pip install -r requirements.txt

# 1. Run full unit + Twilio ConversationRelay WebSocket E2E test suite
python -m unittest discover -s tests -v

# 2. Launch the server & open http://localhost:8000
uvicorn signalzero.server:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000`, click **Connect Live Call**, test **Barge-In Interrupt**, press **`*3`** → type/say **`Equalize cryo valve`** → punch **`4729`** → say **`Launch pod`**, then hang up and reconnect with the same Caller ID to experience **Loop #2 Echo-Loop Continuity** and unlock the hidden **`9104` Black-Box Secret Ending**!

---

## Connecting Your Live Twilio Phone Number

1. Deploy cleanly to Render (`render.yaml` included), Railway, Fly.io, or expose locally via `ngrok http 8000` / Cloudflare Tunnel.
2. Copy `.env.example` → `.env` and set:
   - `PUBLIC_BASE_URL=https://<your-public-domain>`
   - `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`
   - `LLM_API_KEY` + `LLM_API_BASE` + `LLM_MODEL` (any OpenAI-compatible streaming endpoint: OpenAI, OpenRouter, Gemini, or ModelScope)
   - `TWILIO_VALIDATE_SIGNATURE=true`
3. In **Twilio Console → Phone Numbers → Active Numbers**, set **"A call comes in"** webhook to:
   - `https://<your-public-domain>/twiml/voice` (`HTTP POST`)
4. Dial your Twilio number — Dr. Mara Chen picks up immediately on ConversationRelay!

---

## License
MIT License — see [LICENSE](LICENSE).
