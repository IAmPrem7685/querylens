"""Thread-safe per-session DuckDB connection and conversation memory store."""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import duckdb

from app.config import settings
from app.dashboard.schemas import DashboardManifest
from app.data.schemas import DatabaseProfile, SemanticNote

MAX_GLOSSARY_ENTRIES = 30


class SessionNotFoundError(KeyError):
    """Raised when a session ID does not exist or has expired."""


@dataclass
class SessionData:
    """Isolated state for a single user analytics session."""

    session_id: str
    conn: duckdb.DuckDBPyConnection
    profile: DatabaseProfile
    chat_history: list[dict[str, Any]] = field(default_factory=list)
    latest_result_columns: list[str] = field(default_factory=list)
    latest_result_rows: list[dict[str, Any]] = field(default_factory=list)
    active_dashboard: DashboardManifest | None = None
    semantic_notes: dict[str, SemanticNote] = field(default_factory=dict)
    temp_dir: Path | None = None
    created_at: float = field(default_factory=time.time)
    last_accessed: float = field(default_factory=time.time)
    lock: threading.RLock = field(default_factory=threading.RLock)

    def get_prompt_context(
        self, allowed_tables: set[str] | list[str] | None = None
    ) -> str:
        """Render schema prompt context including active session semantic notes and metric rules."""
        with self.lock:
            notes_snapshot = dict(self.semantic_notes)
        return self.profile.to_prompt_context(
            semantic_notes=notes_snapshot or None,
            allowed_tables=allowed_tables,
        )

    def close(self) -> None:
        """Close the DuckDB connection and remove any temporary upload directory."""
        try:
            self.conn.close()
        except Exception:
            pass
        if self.temp_dir and self.temp_dir.exists():
            shutil.rmtree(self.temp_dir, ignore_errors=True)


class SessionStore:
    """In-memory session registry with TTL expiration and cleanup."""

    def __init__(self, ttl_minutes: int = 60) -> None:
        self._ttl_seconds = ttl_minutes * 60
        self._sessions: dict[str, SessionData] = {}
        self._lock = threading.Lock()

    def create_session(
        self,
        conn: duckdb.DuckDBPyConnection,
        profile: DatabaseProfile,
        temp_dir: Path | None = None,
    ) -> SessionData:
        self.cleanup_expired()
        session_id = uuid.uuid4().hex[:16]
        now = time.time()
        session = SessionData(
            session_id=session_id,
            conn=conn,
            profile=profile,
            temp_dir=temp_dir,
            created_at=now,
            last_accessed=now,
        )
        with self._lock:
            self._sessions[session_id] = session
        return session

    def get_session(self, session_id: str) -> SessionData:
        now = time.time()
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise SessionNotFoundError(f"Session '{session_id}' not found.")
            if now - session.last_accessed > self._ttl_seconds:
                self._sessions.pop(session_id, None)
                session.close()
                raise SessionNotFoundError(f"Session '{session_id}' has expired.")
            session.last_accessed = now
            return session

    def record_turn(
        self,
        session_id: str,
        user_prompt: str,
        sql_query: str | None,
        chart_spec: dict[str, Any] | None,
        result_columns: list[str],
        result_rows: list[dict[str, Any]],
    ) -> None:
        session = self.get_session(session_id)
        with session.lock:
            session.latest_result_columns = list(result_columns)
            session.latest_result_rows = list(result_rows)
            session.chat_history.append(
                {
                    "user_prompt": user_prompt,
                    "sql_query": sql_query,
                    "chart_spec": chart_spec,
                }
            )
            # Cap stored memory at 20 turns.
            if len(session.chat_history) > 20:
                session.chat_history = session.chat_history[-20:]

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        session.close()
        return True

    def cleanup_expired(self) -> int:
        now = time.time()
        expired: list[SessionData] = []
        with self._lock:
            expired_ids = [
                sid
                for sid, sess in self._sessions.items()
                if now - sess.last_accessed > self._ttl_seconds
            ]
            for sid in expired_ids:
                expired.append(self._sessions.pop(sid))
        for sess in expired:
            sess.close()
        return len(expired)

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for sess in sessions:
            sess.close()


session_store = SessionStore(ttl_minutes=settings.session_ttl_minutes)
