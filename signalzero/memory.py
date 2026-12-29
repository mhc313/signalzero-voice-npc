"""Privacy-first SQLite caller continuity store for SignalZero's callback time-loop."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from typing import Any, Dict, List, Optional


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_caller_id(raw_caller: str, salt: Optional[str] = None) -> str:
    """Hash raw caller phone number with salt so PII is never stored in plain text."""
    effective_salt = salt or os.environ.get("SIGNALZERO_CALLER_SALT", "signalzero-borealis7-v1")
    normalized = (raw_caller or "anonymous").strip().lower()
    return hashlib.sha256(f"{effective_salt}:{normalized}".encode("utf-8")).hexdigest()[:20]


@dataclass
class CallerProfile:
    caller_hash: str
    call_count: int = 0
    endings_unlocked: List[str] = field(default_factory=list)
    last_ending: Optional[str] = None
    last_bus_used: Optional[str] = None
    discovered_secret_clue: bool = False
    best_remaining_oxygen: float = 0.0
    last_call_at: Optional[str] = None

    @property
    def is_callback(self) -> bool:
        return self.call_count > 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "caller_hash": self.caller_hash,
            "call_count": self.call_count,
            "endings_unlocked": list(self.endings_unlocked),
            "last_ending": self.last_ending,
            "last_bus_used": self.last_bus_used,
            "discovered_secret_clue": self.discovered_secret_clue,
            "best_remaining_oxygen": round(self.best_remaining_oxygen, 1),
            "last_call_at": self.last_call_at,
            "is_callback": self.is_callback,
        }


class CallerMemoryStore:
    """SQLite persistence layer tracking cross-call continuity, endings, and mission archives."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = Path(db_path or os.environ.get("SIGNALZERO_DB_PATH", "signalzero_memory.db"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS callers (
                    caller_hash TEXT PRIMARY KEY,
                    call_count INTEGER NOT NULL DEFAULT 0,
                    endings_unlocked TEXT NOT NULL DEFAULT '[]',
                    last_ending TEXT,
                    last_bus_used TEXT,
                    discovered_secret_clue INTEGER NOT NULL DEFAULT 0,
                    best_remaining_oxygen REAL NOT NULL DEFAULT 0.0,
                    last_call_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS call_archives (
                    call_sid TEXT PRIMARY KEY,
                    caller_hash TEXT NOT NULL,
                    loop_number INTEGER NOT NULL,
                    ending TEXT NOT NULL,
                    remaining_oxygen REAL NOT NULL,
                    interrupt_count INTEGER NOT NULL DEFAULT 0,
                    dtmf_count INTEGER NOT NULL DEFAULT 0,
                    transcript_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def get_or_create_caller(self, raw_caller: str) -> CallerProfile:
        ch = hash_caller_id(raw_caller)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM callers WHERE caller_hash = ?", (ch,)).fetchone()
            if row is None:
                conn.execute("INSERT INTO callers (caller_hash) VALUES (?)", (ch,))
                conn.commit()
                return CallerProfile(caller_hash=ch)
            return CallerProfile(
                caller_hash=row["caller_hash"],
                call_count=int(row["call_count"]),
                endings_unlocked=json.loads(row["endings_unlocked"] or "[]"),
                last_ending=row["last_ending"],
                last_bus_used=row["last_bus_used"],
                discovered_secret_clue=bool(row["discovered_secret_clue"]),
                best_remaining_oxygen=float(row["best_remaining_oxygen"]),
                last_call_at=row["last_call_at"],
            )

    def record_call_completion(
        self,
        raw_caller: str,
        call_sid: str,
        ending: str,
        remaining_oxygen: float,
        last_bus_used: str,
        discovered_secret_clue: bool,
        interrupt_count: int,
        dtmf_count: int,
        transcript: List[Dict[str, Any]],
    ) -> CallerProfile:
        profile = self.get_or_create_caller(raw_caller)
        new_count = profile.call_count + 1
        endings = list(profile.endings_unlocked)
        if ending and ending != "IN_PROGRESS" and ending not in endings:
            endings.append(ending)
        best_o2 = max(profile.best_remaining_oxygen, max(0.0, remaining_oxygen))
        secret = profile.discovered_secret_clue or discovered_secret_clue
        now = utc_now()

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE callers
                SET call_count = ?,
                    endings_unlocked = ?,
                    last_ending = ?,
                    last_bus_used = ?,
                    discovered_secret_clue = ?,
                    best_remaining_oxygen = ?,
                    last_call_at = ?
                WHERE caller_hash = ?
                """,
                (
                    new_count,
                    json.dumps(endings),
                    ending,
                    last_bus_used,
                    1 if secret else 0,
                    best_o2,
                    now,
                    profile.caller_hash,
                ),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO call_archives
                (call_sid, caller_hash, loop_number, ending, remaining_oxygen, interrupt_count, dtmf_count, transcript_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    call_sid,
                    profile.caller_hash,
                    new_count,
                    ending,
                    round(max(0.0, remaining_oxygen), 1),
                    interrupt_count,
                    dtmf_count,
                    json.dumps(transcript[-40:], ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
        return self.get_or_create_caller(raw_caller)

    def recent_archives(self, limit: int = 12) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT call_sid, caller_hash, loop_number, ending, remaining_oxygen,
                       interrupt_count, dtmf_count, created_at
                FROM call_archives
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def ending_stats(self) -> Dict[str, int]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT ending, COUNT(*) AS cnt FROM call_archives GROUP BY ending"
            ).fetchall()
            return {row["ending"]: int(row["cnt"]) for row in rows}
