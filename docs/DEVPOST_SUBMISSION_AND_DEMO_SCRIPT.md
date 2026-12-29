# Devpost Submission Kit & 2:30 Demo Script — SignalZero (Twilio Voice AI Hackathon)

- **Hackathon:** Twilio Voice AI Hackathon (https://twilio.devpost.com/)
- **Track:** **Track 2 — The Voice-First NPC** ($7,500 1st / $3,000 2nd + 6×$1,500 Honorable Mention)
- **Deadline:** January 25, 2027 @ 5:00 PM PT (2027-01-26 09:00 BJT)
- **Public Open-Source Repo (MIT):** `https://github.com/mhc313/signalzero-voice-npc`

---

## 1. Twilio $25 Promo Code & Deployment Checklist (Before Jan 25)
1. **Today (Dec 29):**
   - Sign up for a free Twilio Trial account (no credit card required): https://www.twilio.com/try-twilio
   - Submit the official **$25 Twilio Promo Code request form** now so you're first in line when fulfillment resumes on **Jan 5, 2027**: https://forms.gle/ovVrkQKSnznaJCSC8
2. **Jan 5–10 (Once $25 Promo Code Arrives):**
   - In Twilio Console: `Billing → Overview → Add more funds → Redeem promo code` to unlock **ConversationRelay** and acquire a US Twilio phone number.
   - Deploy `mhc313/signalzero-voice-npc` to Render Free Tier (via `render.yaml`) or Fly.io, set `PUBLIC_BASE_URL`, `TWILIO_*`, and `LLM_API_KEY`, and point your Twilio number's Voice webhook to `https://<your-app>/twiml/voice` (`POST`).
3. **Jan 12–20 (Record Live Call Video & Submit on Devpost):**
   - Record a **2:15–2:45 YouTube video** (strictly under 3:00!) showing a **real live phone call within the first 10 seconds** alongside the live Mission Telemetry Console (`/`).
   - Keep the hosted service + Twilio number active through **February 16, 2027 (5:00 PM PT)** for judging!

---

## 2. Sub-3-Minute YouTube Demo Script (Hook in First 10 Seconds!)

| Time | On Screen | Spoken / Live Call Action |
|---|---|---|
| **0:00–0:15** | Split screen: Phone dialing your live Twilio number + Borealis-7 Live Telemetry Console (`/`). | **LIVE CALL STARTS IMMEDIATELY:** Dr. Mara Chen answers in panic (*"Thank God the emergency relay caught someone! Borealis-7 hull is 96°C, 4 minutes of oxygen..."*). |
| **0:15–0:45** | Show **Live Barge-In Interruption** mid-sentence! | Caller interrupts Mara mid-speech: *"Hold on! Check telemetry first!"* — Mara stops speaking instantly (Twilio `interrupt` event flashes red on console), pivots naturally, and reads the bulkhead clue (`4-7-2-9`). |
| **0:45–1:25** | Show **Real Phone Keypad DTMF** (`*3` → `4729`). | Caller presses `*3` on phone keypad → Bus 3 Thermal Core lights up green on live web dashboard, hull cools to 78°C → Caller says *"Equalize cryo valve"* → punches `4-7-2-9` on keypad → Bulkhead flips **UNLOCKED** → says *"Launch pod!"* → **`EVAC_SURVIVED`** ending! |
| **1:25–2:05** | Show **Echo-Loop Callback Continuity** (Call #2!). | Caller dials the EXACT same number again 10 seconds later → Mara gasps: *"Wait—this is the exact same relay frequency from loop 1! Last time you routed Thermal Core..."* → Caller presses `*2` Comms Array to decode secret `9-1-0-4` → unlocks **`BLACKBOX_ECHO_SECRET`** ending! |
| **2:05–2:35** | Show Architecture Diagram (`README.md`) & green GitHub CI. | Brief walkthrough: Twilio ConversationRelay WebSocket streaming, `X-Twilio-Signature` HMAC-SHA1 security, deterministic physics engine, salted SHA-256 SQLite caller memory, and MIT open-source repo. |
