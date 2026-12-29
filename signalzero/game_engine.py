"""Real-Time Station Borealis-7 Crisis State Engine for SignalZero.

Governs all deterministic physical station subsystems, live oxygen countdown,
phone keypad DTMF overrides, tool executions, and 4 distinct story endings:
  - EVAC_SURVIVED: Stabilize thermal core, equalize cryo-valve, unlock bulkhead (4729), launch evac pod
  - BLACKBOX_ECHO_SECRET: Discover Echo-Loop secret code (9104), stabilize & extract anomaly core + survive
  - SIGNAL_BEACON_ONLY: Boost Comms Array (Bus 2) & fire distress beacon when evacuation is cut off
  - OXYGEN_DEPLETED: Station oxygen reaches 0s before rescue — unlocks callback Echo-Loop continuity
"""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Dict, List, Optional, Tuple

from signalzero.memory import CallerProfile


EVAC_OVERRIDE_CODE = "4729"
SECRET_BLACKBOX_CODE = "9104"

POWER_BUSES = {
    "1": "LIFE_SUPPORT",
    "2": "COMMS_ARRAY",
    "3": "THERMAL_CORE",
    "LIFE_SUPPORT": "LIFE_SUPPORT",
    "COMMS_ARRAY": "COMMS_ARRAY",
    "THERMAL_CORE": "THERMAL_CORE",
}


@dataclass
class StationState:
    call_sid: str
    caller_hash: str
    loop_number: int = 1
    oxygen_seconds: float = 240.0
    hull_temp_c: float = 96.0
    cryo_pressure_bar: float = 8.4
    comms_signal_pct: int = 38
    power_bus: str = "NONE"  # NONE | LIFE_SUPPORT | COMMS_ARRAY | THERMAL_CORE
    cryo_valve: str = "SEALED"  # SEALED | EQUALIZED | VENTED
    bulkhead_unlocked: bool = False
    secret_override_armed: bool = False
    beacon_transmitted: bool = False
    dtmf_buffer: str = ""
    ending: str = "IN_PROGRESS"  # IN_PROGRESS | EVAC_SURVIVED | BLACKBOX_ECHO_SECRET | SIGNAL_BEACON_ONLY | OXYGEN_DEPLETED
    interrupt_count: int = 0
    dtmf_count: int = 0
    last_tool_events: List[str] = field(default_factory=list)
    discovered_clues: List[str] = field(default_factory=list)
    created_monotonic: float = field(default_factory=time.monotonic)
    last_tick_monotonic: float = field(default_factory=time.monotonic)

    @property
    def stress_level(self) -> str:
        if self.ending != "IN_PROGRESS":
            return "RESOLVED"
        if self.oxygen_seconds <= 60.0 or self.hull_temp_c >= 105.0:
            return "CRITICAL"
        if self.oxygen_seconds <= 140.0:
            return "HIGH"
        return "ELEVATED"

    def to_telemetry(self) -> Dict[str, Any]:
        return {
            "call_sid": self.call_sid,
            "caller_hash": self.caller_hash,
            "loop_number": self.loop_number,
            "oxygen_seconds": round(max(0.0, self.oxygen_seconds), 1),
            "hull_temp_c": round(self.hull_temp_c, 1),
            "cryo_pressure_bar": round(self.cryo_pressure_bar, 2),
            "comms_signal_pct": self.comms_signal_pct,
            "power_bus": self.power_bus,
            "cryo_valve": self.cryo_valve,
            "bulkhead_unlocked": self.bulkhead_unlocked,
            "secret_override_armed": self.secret_override_armed,
            "beacon_transmitted": self.beacon_transmitted,
            "dtmf_buffer": self.dtmf_buffer,
            "stress_level": self.stress_level,
            "ending": self.ending,
            "interrupt_count": self.interrupt_count,
            "dtmf_count": self.dtmf_count,
            "discovered_clues": list(self.discovered_clues),
            "last_tool_events": list(self.last_tool_events[-6:]),
        }


class BorealisStationEngine:
    """Deterministic physical crisis simulator backing Dr. Mara Chen's live calls."""

    def __init__(
        self,
        call_sid: str,
        caller_profile: CallerProfile,
        real_time_decay: bool = True,
    ):
        self.caller_profile = caller_profile
        self.real_time_decay = real_time_decay
        self.state = StationState(
            call_sid=call_sid,
            caller_hash=caller_profile.caller_hash,
            loop_number=caller_profile.call_count + 1,
        )
        if caller_profile.is_callback:
            self.state.discovered_clues.append("ECHO_LOOP_ACTIVE")
        if caller_profile.discovered_secret_clue:
            self.state.discovered_clues.append("BLACKBOX_9104_HINT")

    def tick(self, elapsed_override_sec: Optional[float] = None) -> StationState:
        """Advance physical oxygen/thermal simulation according to active power bus."""
        if self.state.ending != "IN_PROGRESS":
            return self.state

        now = time.monotonic()
        if elapsed_override_sec is not None:
            dt = max(0.0, float(elapsed_override_sec))
        elif self.real_time_decay:
            dt = max(0.0, min(30.0, now - self.state.last_tick_monotonic))
        else:
            dt = 0.0
        self.state.last_tick_monotonic = now

        # Oxygen burn rate depends on whether Bus 1 (LIFE_SUPPORT) is powered
        o2_rate = 0.40 if self.state.power_bus == "LIFE_SUPPORT" else 1.0
        self.state.oxygen_seconds = max(0.0, self.state.oxygen_seconds - dt * o2_rate)

        # Thermal behavior depends on Bus 3 (THERMAL_CORE)
        if self.state.power_bus == "THERMAL_CORE":
            self.state.hull_temp_c = max(62.0, self.state.hull_temp_c - dt * 1.1)
        else:
            self.state.hull_temp_c = min(118.0, self.state.hull_temp_c + dt * 0.18)

        if self.state.oxygen_seconds <= 0.0:
            self.state.ending = "SIGNAL_BEACON_ONLY" if self.state.beacon_transmitted else "OXYGEN_DEPLETED"
            self._log_event(f"O2 depleted -> ending={self.state.ending}")
        return self.state

    def _log_event(self, text: str) -> None:
        self.state.last_tool_events.append(text)
        if len(self.state.last_tool_events) > 20:
            self.state.last_tool_events = self.state.last_tool_events[-20:]

    # ---- Tool Actions Callable by Voice Intent, LLM Tools, or DTMF Keypad ----

    def inspect_telemetry(self) -> Dict[str, Any]:
        self.tick()
        if "BULKHEAD_CLUE_4729" not in self.state.discovered_clues:
            self.state.discovered_clues.append("BULKHEAD_CLUE_4729")
        self._log_event("Telemetry scanned: Sector 4, Sub-level 7, Pressure lock 2-9 (code clue 4-7-2-9)")
        data = self.state.to_telemetry()
        data["diagnostic_note"] = (
            "Bulkhead plaque reads Sector 4, Sub-level 7, Emergency Seal 2-9. "
            "Thermal core must drop below 85C before cryo-valve equalization."
        )
        if self.state.loop_number >= 2 or self.state.comms_signal_pct >= 80:
            if "BLACKBOX_9104_HINT" not in self.state.discovered_clues:
                self.state.discovered_clues.append("BLACKBOX_9104_HINT")
            data["blackbox_fragment"] = (
                "Encrypted Echo-Loop log detected: Black-Box extraction override 9-1-0-4."
            )
        return data

    def route_power_bus(self, bus_key: str) -> Tuple[bool, str]:
        self.tick()
        if self.state.ending != "IN_PROGRESS":
            return False, "Station relay already terminated."
        target = POWER_BUSES.get(bus_key.strip().upper())
        if not target:
            return False, f"Unknown bus '{bus_key}'. Valid buses: 1 (LIFE_SUPPORT), 2 (COMMS_ARRAY), 3 (THERMAL_CORE)."
        self.state.power_bus = target
        if target == "LIFE_SUPPORT":
            self.state.comms_signal_pct = max(35, self.state.comms_signal_pct - 5)
            msg = "Bus 1 Life Support online. Oxygen burn dropped 60 percent."
        elif target == "COMMS_ARRAY":
            self.state.comms_signal_pct = 94
            if "BLACKBOX_9104_HINT" not in self.state.discovered_clues:
                self.state.discovered_clues.append("BLACKBOX_9104_HINT")
            msg = "Bus 2 Comms Array boosted to 94 percent. Signal is crystal clear and a hidden black-box override 9-1-0-4 just decoded on the waterfall."
        else:
            self.state.hull_temp_c = max(68.0, self.state.hull_temp_c - 18.0)
            msg = f"Bus 3 Thermal Core engaged. Hull temperature cooling rapidly to {self.state.hull_temp_c:.0f} degrees Celsius—cryo-valve is now safe to equalize."
        self._log_event(f"Power routed -> {target}")
        return True, msg

    def adjust_cryo_valve(self, action: str) -> Tuple[bool, str]:
        self.tick()
        if self.state.ending != "IN_PROGRESS":
            return False, "Station relay already terminated."
        act = action.strip().upper()
        if act == "EQUALIZE":
            if self.state.hull_temp_c > 85.0 and self.state.power_bus != "THERMAL_CORE":
                self.state.oxygen_seconds = max(0.0, self.state.oxygen_seconds - 18.0)
                self._log_event("Cryo equalize rejected: hull too hot (>85C), thermal blowback cost 18s O2")
                return (
                    False,
                    f"Thermal blowback! Hull is still {self.state.hull_temp_c:.0f} degrees Celsius. "
                    "Route power to Bus 3 Thermal Core first, or emergency-vent!",
                )
            self.state.cryo_valve = "EQUALIZED"
            self.state.cryo_pressure_bar = 1.0
            self.state.hull_temp_c = min(self.state.hull_temp_c, 74.0)
            self._log_event("Cryo-valve EQUALIZED (1.0 bar)")
            return True, "Cryo-valve equalized to 1.0 bar! Bulkhead hydraulic lock is ready for the 4-digit override code."
        if act == "EMERGENCY_VENT":
            self.state.cryo_valve = "VENTED"
            self.state.cryo_pressure_bar = 1.2
            self.state.hull_temp_c = 70.0
            self.state.oxygen_seconds = max(0.0, self.state.oxygen_seconds - 35.0)
            self._log_event("Cryo-valve EMERGENCY_VENT (-35s O2, hull cooled to 70C)")
            return (
                True,
                f"Emergency cryo-vent complete! Temperature dropped to 70C, but it cost 35 seconds of oxygen—{self.state.oxygen_seconds:.0f} seconds left. Punch in the bulkhead override now!",
            )
        return False, "Invalid cryo-valve command. Use EQUALIZE or EMERGENCY_VENT."

    def unlock_bulkhead(self, code: str) -> Tuple[bool, str]:
        self.tick()
        if self.state.ending != "IN_PROGRESS":
            return False, "Station relay already terminated."
        digits = "".join(ch for ch in code if ch.isdigit())
        if self.state.cryo_valve == "SEALED":
            self._log_event(f"Bulkhead code {digits} blocked: cryo-valve still SEALED")
            return (
                False,
                "The keypad flashed amber—pressure is still 8.4 bar! Equalize the cryo-valve before unlocking the bulkhead.",
            )
        if digits == EVAC_OVERRIDE_CODE:
            self.state.bulkhead_unlocked = True
            self._log_event("Bulkhead UNLOCKED via 4729")
            return True, "Green light! Bulkhead Seal 4-7-2-9 disengaged! Say launch pod to trigger evacuation!"
        if digits == SECRET_BLACKBOX_CODE:
            self.state.bulkhead_unlocked = True
            self.state.secret_override_armed = True
            self._log_event("Secret Black-Box Override 9104 ACCEPTED")
            return (
                True,
                "Wait—override 9-1-0-4 unlocked BOTH the bulkhead AND the sub-glacial seismic black-box vault! Say launch pod now and I can grab the core and make it out!",
            )
        self.state.oxygen_seconds = max(0.0, self.state.oxygen_seconds - 10.0)
        self._log_event(f"Invalid bulkhead code '{digits}' (-10s O2 lockout)")
        return (
            False,
            f"Access denied on code {digits or 'empty'}! Remember the bulkhead plaque: Sector 4, Sub-level 7, Seal 2-9. Try punching 4-7-2-9 followed by pound.",
        )

    def trigger_evacuation_or_beacon(self, mode: str) -> Tuple[bool, str]:
        self.tick()
        if self.state.ending != "IN_PROGRESS":
            return False, f"Mission already concluded with ending {self.state.ending}."
        m = mode.strip().upper()
        if m == "BEACON":
            if self.state.comms_signal_pct < 70 and self.state.power_bus != "COMMS_ARRAY":
                return False, "Comms signal is only 38 percent! Route power to Bus 2 Comms Array first to punch through the ice."
            self.state.beacon_transmitted = True
            self._log_event("Distress beacon transmitted on high gain")
            if not self.state.bulkhead_unlocked:
                return (
                    True,
                    "Distress beacon transmitted through the ice shelf! Rescue will locate the black box—now let's still get that bulkhead open if we have oxygen!",
                )
            return True, "Distress beacon transmitted AND bulkhead is open—launch the evac pod!"
        if m == "EVAC":
            if not self.state.bulkhead_unlocked:
                return False, "Can't launch—the bulkhead is still locked! Equalize the cryo-valve and enter 4-7-2-9 first."
            if self.state.secret_override_armed:
                self.state.ending = "BLACKBOX_ECHO_SECRET"
                self._log_event("ENDING: BLACKBOX_ECHO_SECRET")
                return (
                    True,
                    f"Pod away! I have the seismic black-box core and {self.state.oxygen_seconds:.0f} seconds of oxygen to spare. You broke the Borealis-7 time loop—thank you!",
                )
            self.state.ending = "EVAC_SURVIVED"
            self._log_event("ENDING: EVAC_SURVIVED")
            return (
                True,
                f"Evacuation pod launched with {self.state.oxygen_seconds:.0f} seconds of oxygen remaining! Breaking through the glacial shelf now—you saved my life! Call back if you want to chase the hidden black-box ending.",
            )
        return False, "Unknown mode. Use EVAC or BEACON."

    # ---- Phone Keypad DTMF Handler (Real Twilio `dtmf` Events) ----

    def handle_dtmf_digit(self, digit: str) -> Tuple[str, Dict[str, Any]]:
        """Process a single phone keypad digit (`0-9`, `*`, `#`) immediately during a live call."""
        self.tick()
        self.state.dtmf_count += 1
        d = (digit or "").strip()

        if d == "*":
            self.state.dtmf_buffer = "*"
            return "Bus selector armed. Press 1 for Life Support, 2 for Comms, or 3 for Thermal Core.", self.state.to_telemetry()

        if self.state.dtmf_buffer == "*" and d in ("1", "2", "3"):
            self.state.dtmf_buffer = ""
            _, msg = self.route_power_bus(d)
            return msg, self.state.to_telemetry()

        if d == "0" and not self.state.dtmf_buffer:
            info = self.inspect_telemetry()
            return (
                f"Telemetry ping: {info['oxygen_seconds']:.0f} seconds oxygen, hull {info['hull_temp_c']:.0f}C, "
                f"bus {info['power_bus']}, valve {info['cryo_valve']}, bulkhead {'OPEN' if info['bulkhead_unlocked'] else 'LOCKED'}.",
                info,
            )

        if d == "#":
            code = self.state.dtmf_buffer.lstrip("*")
            self.state.dtmf_buffer = ""
            if len(code) == 4:
                _, msg = self.unlock_bulkhead(code)
                return msg, self.state.to_telemetry()
            return "Keypad buffer cleared. Enter a 4-digit override followed by pound, or star plus 1, 2, or 3 to route power.", self.state.to_telemetry()

        if d.isdigit():
            self.state.dtmf_buffer = (self.state.dtmf_buffer.lstrip("*") + d)[-4:]
            if len(self.state.dtmf_buffer) == 4:
                code = self.state.dtmf_buffer
                self.state.dtmf_buffer = ""
                _, msg = self.unlock_bulkhead(code)
                return msg, self.state.to_telemetry()
            return f"Keypad digit {d} logged ({len(self.state.dtmf_buffer)} of 4).", self.state.to_telemetry()

        return f"Unrecognized keypad tone '{d}'.", self.state.to_telemetry()
