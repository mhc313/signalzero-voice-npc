"""Voice-First Streaming NPC Brain for Dr. Mara Chen (Station Borealis-7 / SignalZero).

Features:
  - Pluggable OpenAI-compatible streaming SSE backend (`LLM_API_KEY` + `LLM_API_BASE` + `LLM_MODEL`)
    for token-by-token voice responses over Twilio ConversationRelay.
  - Rich offline deterministic NPC brain with real live tool execution so demos, browser calls,
    and CI tests run cleanly with zero paid API keys.
  - True barge-in awareness: tracks interrupted assistant turns (`utteranceUntilInterrupt`) and
    cancels mid-stream generation immediately when the caller interrupts.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx

from signalzero.game_engine import BorealisStationEngine


_CODE_RE = re.compile(r"\b(\d[\s\-]?\d[\s\-]?\d[\s\-]?\d)\b")


def sanitize_for_tts(text: str) -> str:
    """Remove markdown artifacts so Twilio TTS reads cleanly and naturally."""
    cleaned = re.sub(r"[*_`#>]+", "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def build_welcome_greeting(engine: BorealisStationEngine) -> str:
    p = engine.caller_profile
    if p.is_callback:
        prev = p.last_ending or "OXYGEN_DEPLETED"
        bus_hint = f" Last time you routed {p.last_bus_used}." if p.last_bus_used and p.last_bus_used != "NONE" else ""
        return (
            f"Wait—this is the exact same relay frequency from loop {p.call_count}! "
            f"Dr. Mara Chen, Borealis-7.{bus_hint} Last run ended in {prev.replace('_', ' ').lower()}. "
            "We have 240 seconds of oxygen—tell me which power bus to pull, or press star 1, star 2, or star 3 on your keypad!"
        )
    return (
        "Thank God the emergency relay caught someone! This is Dr. Mara Chen trapped inside "
        "Antarctic Station Borealis-7. Hull is overheating at 96 degrees, bulkhead is sealed, "
        "and I have 4 minutes of oxygen—tell me what to check first, or press star 3 on your keypad to cool the thermal core!"
    )


class SignalZeroBrain:
    """Streaming NPC engine combining real station tool calls with voice-first dialogue."""

    def __init__(
        self,
        engine: BorealisStationEngine,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        model: Optional[str] = None,
    ):
        self.engine = engine
        self.api_key = api_key if api_key is not None else os.environ.get("LLM_API_KEY", "")
        self.api_base = (api_base or os.environ.get("LLM_API_BASE", "https://api.openai.com/v1")).rstrip("/")
        self.model = model or os.environ.get("LLM_MODEL", "gpt-4o-mini")
        self.history: List[Dict[str, str]] = []
        self.last_interrupted_fragment: Optional[str] = None

    def record_barge_in(self, utterance_until_interrupt: str) -> None:
        self.engine.state.interrupt_count += 1
        frag = sanitize_for_tts(utterance_until_interrupt)
        self.last_interrupted_fragment = frag
        if self.history and self.history[-1]["role"] == "assistant":
            self.history[-1]["content"] = f"{frag} [INTERRUPTED BY CALLER]"
        elif frag:
            self.history.append({"role": "assistant", "content": f"{frag} [INTERRUPTED BY CALLER]"})

    def _execute_intent_tools(self, user_text: str) -> Tuple[List[str], List[str]]:
        """Deterministically execute physical station tools implied by the caller's spoken command."""
        low = (user_text or "").lower()
        tools_called: List[str] = []
        tool_results: List[str] = []

        # 1. Explicit 4-digit bulkhead override code in speech
        m_code = _CODE_RE.search(low)
        if m_code and any(k in low for k in ("code", "override", "unlock", "bulkhead", "door", "open", "enter", "punch", "密码", "开门", "舱门")):
            digits = re.sub(r"\D", "", m_code.group(1))
            _, msg = self.engine.unlock_bulkhead(digits)
            tools_called.append(f"unlock_bulkhead({digits})")
            tool_results.append(msg)
        elif m_code and re.sub(r"\D", "", m_code.group(1)) in ("4729", "9104"):
            digits = re.sub(r"\D", "", m_code.group(1))
            _, msg = self.engine.unlock_bulkhead(digits)
            tools_called.append(f"unlock_bulkhead({digits})")
            tool_results.append(msg)

        # 2. Power bus routing
        if any(k in low for k in ("bus 3", "bus three", "thermal", "cool", "reactor", "heat", "hot", "3号", "热", "冷却")):
            _, msg = self.engine.route_power_bus("THERMAL_CORE")
            tools_called.append("route_power_bus(THERMAL_CORE)")
            tool_results.append(msg)
        elif any(k in low for k in ("bus 1", "bus one", "life support", "oxygen", "save air", "1号", "氧气", "维生")):
            _, msg = self.engine.route_power_bus("LIFE_SUPPORT")
            tools_called.append("route_power_bus(LIFE_SUPPORT)")
            tool_results.append(msg)
        elif any(k in low for k in ("bus 2", "bus two", "comms", "radio", "signal", "antenna", "2号", "通信", "信号")):
            _, msg = self.engine.route_power_bus("COMMS_ARRAY")
            tools_called.append("route_power_bus(COMMS_ARRAY)")
            tool_results.append(msg)

        # 3. Cryo-valve equalization or emergency vent
        if any(k in low for k in ("emergency vent", "force vent", "purge", "紧急泄压")):
            _, msg = self.engine.adjust_cryo_valve("EMERGENCY_VENT")
            tools_called.append("adjust_cryo_valve(EMERGENCY_VENT)")
            tool_results.append(msg)
        elif any(k in low for k in ("equalize", "valve", "pressure", "cryo", "减压", "平衡", "阀门")):
            _, msg = self.engine.adjust_cryo_valve("EQUALIZE")
            tools_called.append("adjust_cryo_valve(EQUALIZE)")
            tool_results.append(msg)

        # 4. Launch evacuation pod or fire distress beacon
        if any(k in low for k in ("launch", "evac", "escape", "pod", "get out", "发射", "撤离", "逃生")):
            _, msg = self.engine.trigger_evacuation_or_beacon("EVAC")
            tools_called.append("trigger_evacuation_or_beacon(EVAC)")
            tool_results.append(msg)
        elif any(k in low for k in ("beacon", "distress", "transmit", "sos", "信标", "求救")):
            _, msg = self.engine.trigger_evacuation_or_beacon("BEACON")
            tools_called.append("trigger_evacuation_or_beacon(BEACON)")
            tool_results.append(msg)

        # 5. Telemetry / clue / plaque inspection
        if not tools_called and any(
            k in low for k in ("status", "check", "telemetry", "clue", "code", "plaque", "what", "where", "help", "see", "read", "状态", "检查", "线索", "密码")
        ):
            info = self.engine.inspect_telemetry()
            tools_called.append("inspect_telemetry()")
            note = (
                f"Oxygen {info['oxygen_seconds']:.0f}s, hull {info['hull_temp_c']:.0f}C, "
                f"bus {info['power_bus']}, valve {info['cryo_valve']}. {info['diagnostic_note']}"
            )
            if "blackbox_fragment" in info:
                note += " " + info["blackbox_fragment"]
            tool_results.append(note)

        return tools_called, tool_results

    def _build_offline_reply(self, user_text: str, tool_results: List[str], was_interrupted: bool) -> str:
        st = self.engine.state
        prefix = "Copy, stopping—I heard you! " if was_interrupted else ""

        if st.ending != "IN_PROGRESS" and tool_results:
            return sanitize_for_tts(prefix + " ".join(tool_results))

        if tool_results:
            core = " ".join(tool_results)
            # Add concise voice-first next cue based on physical state
            if not st.bulkhead_unlocked and st.cryo_valve != "SEALED":
                cue = " Punch 4-7-2-9 on your phone keypad—or say unlock bulkhead 4729!"
            elif st.bulkhead_unlocked and st.ending == "IN_PROGRESS":
                cue = " Say launch pod right now!"
            elif st.power_bus == "THERMAL_CORE" and st.cryo_valve == "SEALED":
                cue = " Tell me to equalize the cryo-valve now!"
            else:
                cue = ""
            return sanitize_for_tts(prefix + core + cue)

        # Unrecognized or open-ended speech stays 100% in-character and guides the caller
        urgency = "Oxygen is critical! " if st.stress_level == "CRITICAL" else ""
        return sanitize_for_tts(
            f"{prefix}{urgency}Static broke up your transmission, say again! "
            f"Right now hull is {st.hull_temp_c:.0f}C with {st.oxygen_seconds:.0f} seconds of oxygen. "
            "Ask me to check telemetry, route power to Bus 3 Thermal Core, or press star 3 on your keypad!"
        )

    def _system_prompt(self, tool_results: List[str], was_interrupted: bool) -> str:
        st = self.engine.state.to_telemetry()
        barge_note = (
            f"The caller just interrupted you mid-sentence after: '{self.last_interrupted_fragment}'. "
            "Acknowledge the interruption naturally in 2-4 words and pivot immediately."
            if was_interrupted
            else ""
        )
        return (
            "You are Dr. Mara Chen, Communications Officer trapped in Antarctic Sub-Glacial Station Borealis-7 "
            "(call sign SignalZero). You are speaking over a live emergency telephone call.\n"
            "VOICE RULES: Respond in 1 to 3 short, punchy spoken sentences (under 45 words total). "
            "NO markdown, NO bullet points, NO asterisks, NO stage directions in parentheses. Speak like a real human under pressure.\n"
            f"LIVE TELEMETRY: {json.dumps(st)}\n"
            f"TOOL RESULTS THIS TURN: {json.dumps(tool_results)}\n"
            f"{barge_note}\n"
            "Stay strictly consistent with the telemetry and tool results above; never invent false subsystem states."
        )

    async def _stream_openai_compat(
        self,
        system_prompt: str,
        user_text: str,
        cancel_event: asyncio.Event,
    ) -> AsyncIterator[str]:
        url = f"{self.api_base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(self.history[-8:])
        messages.append({"role": "user", "content": user_text})

        body = {
            "model": self.model,
            "temperature": 0.4,
            "max_tokens": 110,
            "stream": True,
            "messages": messages,
        }
        async with httpx.AsyncClient(timeout=25.0) as client:
            async with client.stream("POST", url, headers=headers, json=body) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if cancel_event.is_set():
                        return
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        return
                    try:
                        chunk = json.loads(payload)
                        delta = chunk["choices"][0]["delta"].get("content", "")
                        if delta:
                            yield sanitize_for_tts(delta) if "*" in delta or "`" in delta else delta
                    except Exception:
                        continue

    async def stream_turn(
        self,
        user_text: str,
        cancel_event: asyncio.Event,
    ) -> AsyncIterator[Tuple[str, bool, List[str]]]:
        """Yield `(token_chunk, is_last, tools_called)` for Twilio ConversationRelay streaming."""
        self.engine.tick()
        was_interrupted = self.last_interrupted_fragment is not None
        tools_called, tool_results = self._execute_intent_tools(user_text)
        self.history.append({"role": "user", "content": user_text})

        accumulated: List[str] = []
        used_live_llm = False

        if self.api_key:
            try:
                sys_p = self._system_prompt(tool_results, was_interrupted)
                async for token in self._stream_openai_compat(sys_p, user_text, cancel_event):
                    if cancel_event.is_set():
                        break
                    used_live_llm = True
                    accumulated.append(token)
                    yield token, False, tools_called
                if used_live_llm and not cancel_event.is_set():
                    yield "", True, tools_called
            except Exception:
                used_live_llm = False
                accumulated.clear()

        if not used_live_llm:
            reply = self._build_offline_reply(user_text, tool_results, was_interrupted)
            # Stream sentence/phrase chunks to mimic low-latency LLM token streaming & allow mid-stream barge-in
            words = reply.split(" ")
            chunk_size = 6
            chunks = [" ".join(words[i:i + chunk_size]) for i in range(0, len(words), chunk_size)]
            for idx, ch in enumerate(chunks):
                if cancel_event.is_set():
                    break
                piece = ch + (" " if idx < len(chunks) - 1 else "")
                accumulated.append(piece)
                is_last = idx == len(chunks) - 1
                yield piece, is_last, tools_called
                if not is_last:
                    await asyncio.sleep(0.01)

        self.last_interrupted_fragment = None
        if accumulated:
            self.history.append({"role": "assistant", "content": "".join(accumulated).strip()})
