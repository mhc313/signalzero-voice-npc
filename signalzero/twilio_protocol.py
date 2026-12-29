"""Authentic Twilio ConversationRelay, Media Streams, Signature Security & REST helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from typing import Any, Dict, Optional
from xml.sax.saxutils import quoteattr

import httpx


def http_to_ws_url(base_url: str, path: str) -> str:
    clean = base_url.rstrip("/")
    if clean.startswith("https://"):
        ws_base = "wss://" + clean[len("https://"):]
    elif clean.startswith("http://"):
        ws_base = "ws://" + clean[len("http://"):]
    else:
        ws_base = clean
    return f"{ws_base}/{path.lstrip('/')}"


def build_conversation_relay_twiml(
    ws_url: str,
    welcome_greeting: str,
    tts_provider: Optional[str] = None,
    voice: Optional[str] = None,
    language: Optional[str] = None,
    dtmf_detection: bool = True,
    interruptible: bool = True,
) -> str:
    """Build valid Twilio TwiML connecting an inbound/outbound call to ConversationRelay."""
    provider = tts_provider or os.environ.get("CONVERSATION_RELAY_TTS_PROVIDER", "Google")
    v = voice or os.environ.get("CONVERSATION_RELAY_VOICE", "en-US-Journey-F")
    lang = language or os.environ.get("CONVERSATION_RELAY_LANGUAGE", "en-US")
    dtmf_str = "true" if dtmf_detection else "false"
    int_str = "true" if interruptible else "false"

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        "  <Connect>\n"
        f"    <ConversationRelay\n"
        f"      url={quoteattr(ws_url)}\n"
        f"      welcomeGreeting={quoteattr(welcome_greeting)}\n"
        f"      ttsProvider={quoteattr(provider)}\n"
        f"      voice={quoteattr(v)}\n"
        f"      language={quoteattr(lang)}\n"
        f"      dtmfDetection={quoteattr(dtmf_str)}\n"
        f"      interruptible={quoteattr(int_str)}\n"
        f"      welcomeGreetingInterruptible={quoteattr(int_str)}\n"
        "    />\n"
        "  </Connect>\n"
        "</Response>"
    )


def build_media_streams_twiml(ws_url: str, intro_say: str) -> str:
    """Build fallback Twilio Media Streams TwiML compatible with raw trial accounts."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        f"  <Say voice=\"Polly.Joanna-Neural\">{intro_say}</Say>\n"
        "  <Connect>\n"
        f"    <Stream url={quoteattr(ws_url)} />\n"
        "  </Connect>\n"
        "</Response>"
    )


def compute_twilio_signature(url: str, params: Dict[str, str], auth_token: str) -> str:
    """Compute official Twilio X-Twilio-Signature (HMAC-SHA1 base64)."""
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params.keys()))
    mac = hmac.new(auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(mac).decode("utf-8")


def verify_twilio_signature(url: str, params: Dict[str, str], signature: str, auth_token: str) -> bool:
    if not auth_token or not signature:
        return False
    expected = compute_twilio_signature(url, params, auth_token)
    return hmac.compare_digest(expected, signature.strip())


async def trigger_outbound_call(
    to_number: str,
    twiml_url: str,
    account_sid: Optional[str] = None,
    auth_token: Optional[str] = None,
    from_number: Optional[str] = None,
) -> Dict[str, Any]:
    """Place a live outbound distress call via Twilio REST API v2010."""
    sid = account_sid or os.environ.get("TWILIO_ACCOUNT_SID", "")
    token = auth_token or os.environ.get("TWILIO_AUTH_TOKEN", "")
    frm = from_number or os.environ.get("TWILIO_PHONE_NUMBER", "")
    if not (sid and token and frm):
        raise RuntimeError(
            "Twilio credentials (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER) are not configured."
        )

    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json"
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            url,
            auth=(sid, token),
            data={"To": to_number, "From": frm, "Url": twiml_url, "Method": "POST"},
        )
        resp.raise_for_status()
        return resp.json()


async def send_debrief_sms(
    to_number: str,
    body: str,
    account_sid: Optional[str] = None,
    auth_token: Optional[str] = None,
    from_number: Optional[str] = None,
) -> Dict[str, Any]:
    """Send post-call Mission Black-Box debrief SMS via Twilio REST API."""
    sid = account_sid or os.environ.get("TWILIO_ACCOUNT_SID", "")
    token = auth_token or os.environ.get("TWILIO_AUTH_TOKEN", "")
    frm = from_number or os.environ.get("TWILIO_PHONE_NUMBER", "")
    if not (sid and token and frm):
        raise RuntimeError("Twilio SMS credentials are not configured.")

    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            url,
            auth=(sid, token),
            data={"To": to_number, "From": frm, "Body": body[:1400]},
        )
        resp.raise_for_status()
        return resp.json()
