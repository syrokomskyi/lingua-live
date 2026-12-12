"""Durable SQLite storage.

SQLite is the source of truth. A single writer connection is serialized through
one in-process lock; readers open short-lived separate connections. Model and
network work never happens inside a database transaction.
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .contracts import (
    AZURE_PROVIDER_ID,
    SUPPORTED_LANGUAGES,
    TARGET_LANGUAGES,
    SegmentRecord,
    SegmentState,
    SessionRecord,
    SessionState,
)
from .quota import QuotaBlockedError, estimate_billable_chars, iso_now

SCHEMA_VERSION = 1
SEGMENT_STATES = tuple(state.value for state in SegmentState)
MAX_PENDING_PCM_BYTES = 512 * 1024 * 1024
MAX_PENDING_PCM_AGE_HOURS = 24


class StorageCapError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class StorageStats:
    db_bytes: int
    wal_bytes: int
    pending_pcm_bytes: int
    data_dir_bytes: int
    free_bytes: int


class Storage:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir.resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "history.sqlite3"
        self._write_lock = threading.RLock()
        self._conn = self._connect()
        self._conn.execute("PRAGMA synchronous=FULL")
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def close(self) -> None:
        with self._write_lock:
            self._conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
        finally:
            conn.close()

    def _initialize(self) -> None:
        states = ",".join(f"'{s}'" for s in SEGMENT_STATES)
        with self._write_lock:
            self._conn.executescript(
                f"""
                CREATE TABLE IF NOT EXISTS sessions (
                  id TEXT PRIMARY KEY,
                  title TEXT NOT NULL,
                  created_at TEXT NOT NULL,
                  ended_at TEXT NULL,
                  state TEXT NOT NULL CHECK(state IN ('OPEN','CLOSED','INTERRUPTED')),
                  target_lang TEXT NOT NULL CHECK(target_lang IN ('de','en','ru','uk')),
                  source_mode TEXT NOT NULL,
                  profile_id TEXT NOT NULL,
                  generation INTEGER NOT NULL CHECK(generation >= 1),
                  projection_revision INTEGER NOT NULL DEFAULT 0 CHECK(projection_revision >= 0)
                );
                CREATE TABLE IF NOT EXISTS segments (
                  id TEXT PRIMARY KEY,
                  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                  sequence INTEGER NOT NULL CHECK(sequence >= 0),
                  start_ms INTEGER NOT NULL CHECK(start_ms >= 0),
                  end_ms INTEGER NOT NULL CHECK(end_ms > start_ms),
                  state TEXT NOT NULL CHECK(state IN ({states})),
                  source_lang TEXT NULL CHECK(source_lang IS NULL OR source_lang IN ('ru','uk','en','de')),
                  source_text TEXT NULL CHECK(source_text IS NULL OR length(trim(source_text)) > 0),
                  target_text TEXT NULL CHECK(target_text IS NULL OR length(trim(target_text)) > 0),
                  pending_pcm BLOB NULL,
                  asr_model_revision TEXT NULL,
                  mt_provider TEXT NULL,
                  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
                  next_attempt_at TEXT NULL,
                  error_code TEXT NULL,
                  completed_at TEXT NULL,
                  speech_end_ms INTEGER NULL,
                  created_at TEXT NULL,
                  UNIQUE(session_id, sequence)
                );
                CREATE INDEX IF NOT EXISTS idx_segments_state_next
                  ON segments(state, next_attempt_at);
                CREATE INDEX IF NOT EXISTS idx_segments_session_sequence
                  ON segments(session_id, sequence);
                CREATE TABLE IF NOT EXISTS events (
                  id TEXT PRIMARY KEY,
                  session_id TEXT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                  type TEXT NOT NULL,
                  start_ms INTEGER NULL,
                  end_ms INTEGER NULL,
                  created_at TEXT NOT NULL,
                  safe_detail TEXT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, created_at);
                CREATE TABLE IF NOT EXISTS quota_attempts (
                  attempt_id TEXT PRIMARY KEY,
                  segment_id TEXT NULL,
                  profile_id TEXT NOT NULL,
                  reserved_at TEXT NOT NULL,
                  charged_estimate_chars INTEGER NOT NULL CHECK(charged_estimate_chars >= 0),
                  outcome TEXT NOT NULL CHECK(outcome IN ('RESERVED','SUCCESS','FAILED','UNCERTAIN')),
                  safe_status TEXT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_quota_reserved_at ON quota_attempts(reserved_at);
                CREATE TABLE IF NOT EXISTS meta (
                  key TEXT PRIMARY KEY,
                  value TEXT NOT NULL
                );
                PRAGMA user_version={SCHEMA_VERSION};
                """
            )
        columns = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(segments)").fetchall()
        }
        if "created_at" not in columns:
            self._conn.execute("ALTER TABLE segments ADD COLUMN created_at TEXT NULL")
        if "speech_end_ms" not in columns:
            self._conn.execute("ALTER TABLE segments ADD COLUMN speech_end_ms INTEGER NULL")

    def add_event(
        self,
        *,
        session_id: str | None,
        event_type: str,
        start_ms: int | None = None,
        end_ms: int | None = None,
        safe_detail: str | None = None,
    ) -> str:
        event_id = str(uuid.uuid4())
        if safe_detail is not None and len(safe_detail) > 300:
            safe_detail = safe_detail[:300]
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO events(id, session_id, type, start_ms, end_ms, created_at, safe_detail) VALUES(?,?,?,?,?,?,?)",
                (event_id, session_id, event_type, start_ms, end_ms, iso_now(), safe_detail),
            )
        return event_id

    def create_session(
        self, *, title: str, target_lang: str, source_mode: str, profile_id: str
    ) -> str:
        if target_lang not in TARGET_LANGUAGES:
            raise ValueError("unsupported target language")
        if source_mode != "auto" and source_mode not in SUPPORTED_LANGUAGES:
            raise ValueError("unsupported source mode")
        session_id = str(uuid.uuid4())
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO sessions(id,title,created_at,ended_at,state,target_lang,source_mode,profile_id,generation,projection_revision)
                VALUES(?,?,?,NULL,'OPEN',?,?,?,1,0)
                """,
                (
                    session_id,
                    title.strip() or "Untitled session",
                    iso_now(),
                    target_lang,
                    source_mode,
                    profile_id,
                ),
            )
        return session_id

    def close_session(self, session_id: str, *, interrupted: bool = False) -> None:
        state = SessionState.INTERRUPTED.value if interrupted else SessionState.CLOSED.value
        with self._tx() as conn:
            conn.execute(
                "UPDATE sessions SET state=?, ended_at=? WHERE id=? AND state='OPEN'",
                (state, iso_now(), session_id),
            )

    def recover_startup(self) -> None:
        """Recover leases after process death without refunding reservations."""

        with self._tx() as conn:
            conn.execute("UPDATE segments SET state='RECOGNIZED' WHERE state='TRANSLATING'")
            open_sessions = [
                row["id"] for row in conn.execute("SELECT id FROM sessions WHERE state='OPEN'")
            ]
            for session_id in open_sessions:
                conn.execute(
                    "UPDATE sessions SET state='INTERRUPTED', ended_at=? WHERE id=? AND state='OPEN'",
                    (iso_now(), session_id),
                )
                conn.execute(
                    "INSERT INTO events(id,session_id,type,start_ms,end_ms,created_at,safe_detail) VALUES(?,?,?,NULL,NULL,?,?)",
                    (
                        str(uuid.uuid4()),
                        session_id,
                        "unknown_tail_gap",
                        iso_now(),
                        "process stopped before capture tail was committed",
                    ),
                )

    def get_session(self, session_id: str) -> SessionRecord | None:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        return self._session(row) if row else None

    def list_sessions(self, *, search: str | None = None) -> list[SessionRecord]:
        query = "SELECT DISTINCT s.* FROM sessions s"
        params: list[object] = []
        if search:
            query += " LEFT JOIN segments g ON g.session_id=s.id WHERE (s.title LIKE ? OR g.source_text LIKE ? OR g.target_text LIKE ?)"
            needle = f"%{search}%"
            params = [needle, needle, needle]
        query += " ORDER BY s.created_at DESC"
        with self._read() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._session(row) for row in rows]

    def set_projection_revision(self, session_id: str, revision: int) -> None:
        if revision < 0:
            raise ValueError("projection revision must be non-negative")
        with self._tx() as conn:
            conn.execute(
                "UPDATE sessions SET projection_revision=? WHERE id=?", (revision, session_id)
            )

    def rename_session(self, session_id: str, title: str) -> bool:
        if not title.strip():
            raise ValueError("title must not be empty")
        with self._tx() as conn:
            cur = conn.execute(
                "UPDATE sessions SET title=? WHERE id=?", (title.strip(), session_id)
            )
            return cur.rowcount == 1

    def delete_session(self, session_id: str) -> bool:
        with self._tx() as conn:
            cur = conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            return cur.rowcount == 1

    def _expire_old_pending_pcm(self, conn: sqlite3.Connection) -> None:
        cutoff = (
            (datetime.now(UTC) - timedelta(hours=MAX_PENDING_PCM_AGE_HOURS))
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        rows = conn.execute(
            """SELECT id, session_id FROM segments
               WHERE pending_pcm IS NOT NULL AND created_at IS NOT NULL AND created_at<?
                 AND state IN ('CAPTURED','NEEDS_LANGUAGE','ASR_FAILED')""",
            (cutoff,),
        ).fetchall()
        for row in rows:
            conn.execute(
                "UPDATE segments SET pending_pcm=NULL, state='ASR_FAILED', error_code='pcm_expired' WHERE id=?",
                (row["id"],),
            )
            conn.execute(
                "INSERT INTO events(id,session_id,type,created_at,safe_detail) VALUES(?,?,?,?,?)",
                (
                    str(uuid.uuid4()),
                    row["session_id"],
                    "pcm_expired",
                    iso_now(),
                    "unprocessed pending PCM expired after 24h cap",
                ),
            )

    def add_captured_segment(
        self,
        *,
        session_id: str,
        start_ms: int,
        end_ms: int,
        pcm16le: bytes,
        speech_end_ms: int | None = None,
    ) -> tuple[str, int]:
        if not pcm16le:
            raise ValueError("captured PCM must not be empty")
        if end_ms <= start_ms or start_ms < 0:
            raise ValueError("invalid segment time interval")
        segment_id = str(uuid.uuid4())
        with self._tx() as conn:
            self._expire_old_pending_pcm(conn)
            row = conn.execute(
                "SELECT COALESCE(MAX(sequence)+1,0) AS seq FROM segments WHERE session_id=?",
                (session_id,),
            ).fetchone()
            sequence = int(row["seq"])
            pcm_row = conn.execute(
                "SELECT COALESCE(SUM(length(pending_pcm)),0) AS total FROM segments"
            ).fetchone()
            if int(pcm_row["total"]) + len(pcm16le) > MAX_PENDING_PCM_BYTES:
                raise StorageCapError("pending_pcm_cap")
            conn.execute(
                """
                INSERT INTO segments(id,session_id,sequence,start_ms,end_ms,state,pending_pcm,attempt_count,created_at,speech_end_ms)
                VALUES(?,?,?,?,?,'CAPTURED',?,0,?,?)
                """,
                (
                    segment_id,
                    session_id,
                    sequence,
                    start_ms,
                    end_ms,
                    sqlite3.Binary(pcm16le),
                    iso_now(),
                    speech_end_ms if speech_end_ms is not None else end_ms,
                ),
            )
        return segment_id, sequence

    def get_segment(self, segment_id: str) -> SegmentRecord | None:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM segments WHERE id=?", (segment_id,)).fetchone()
        return self._segment(row) if row else None

    def next_asr_job(self, current_session_id: str | None) -> SegmentRecord | None:
        with self._read() as conn:
            row = conn.execute(
                """
                SELECT * FROM segments WHERE state='CAPTURED'
                ORDER BY CASE WHEN session_id=? THEN 0 ELSE 1 END, session_id, sequence
                LIMIT 1
                """,
                (current_session_id or "",),
            ).fetchone()
        return self._segment(row) if row else None

    def complete_asr_recognized(
        self, *, segment_id: str, text: str, source_lang: str, model_revision: str
    ) -> bool:
        if source_lang not in SUPPORTED_LANGUAGES:
            raise ValueError("unsupported recognized language")
        if not text.strip():
            raise ValueError("recognized text must not be empty")
        with self._tx() as conn:
            cur = conn.execute(
                """
                UPDATE segments
                SET state='RECOGNIZED', source_text=?, source_lang=?, pending_pcm=NULL,
                    asr_model_revision=?, error_code=NULL
                WHERE id=? AND state='CAPTURED'
                """,
                (text, source_lang, model_revision, segment_id),
            )
            return cur.rowcount == 1

    def complete_asr_needs_language(
        self, *, segment_id: str, text: str | None, model_revision: str
    ) -> bool:
        with self._tx() as conn:
            cur = conn.execute(
                """
                UPDATE segments
                SET state='NEEDS_LANGUAGE', source_text=?, asr_model_revision=?, error_code='needs_language'
                WHERE id=? AND state='CAPTURED'
                """,
                (text if text and text.strip() else None, model_revision, segment_id),
            )
            return cur.rowcount == 1

    def promote_needs_language(self, *, session_id: str, source_lang: str) -> int:
        """Use the confirmed session language for earlier undecided segments.

        This does not rerun ASR; it removes the one-time startup ambiguity from
        segments whose recognition text was already produced and whose PCM has
        already been cleared.
        """
        with self._tx() as conn:
            rows = conn.execute(
                """SELECT id FROM segments
                   WHERE session_id=? AND state='NEEDS_LANGUAGE' AND source_text IS NOT NULL""",
                (session_id,),
            ).fetchall()
            for row in rows:
                conn.execute(
                    """UPDATE segments SET state='RECOGNIZED', source_lang=?, error_code=NULL, pending_pcm=NULL
                       WHERE id=? AND state='NEEDS_LANGUAGE'""",
                    (source_lang, row["id"]),
                )
                conn.execute(
                    "INSERT INTO events(id,session_id,type,created_at,safe_detail) VALUES(?,?,?,?,?)",
                    (
                        str(uuid.uuid4()),
                        session_id,
                        "state_transition",
                        iso_now(),
                        f"{row['id']}: NEEDS_LANGUAGE -> RECOGNIZED",
                    ),
                )
        return len(rows)

    def complete_asr_terminal(
        self, *, segment_id: str, state: SegmentState, model_revision: str, error_code: str | None
    ) -> bool:
        if state not in {SegmentState.NO_SPEECH, SegmentState.ASR_FAILED}:
            raise ValueError("terminal ASR state must be NO_SPEECH or ASR_FAILED")
        with self._tx() as conn:
            cur = conn.execute(
                """
                UPDATE segments
                SET state=?, pending_pcm=CASE WHEN ?='NO_SPEECH' THEN NULL ELSE pending_pcm END,
                    asr_model_revision=?, error_code=?
                WHERE id=? AND state='CAPTURED'
                """,
                (state.value, state.value, model_revision, error_code, segment_id),
            )
            return cur.rowcount == 1

    def eligible_translation_segments(
        self, *, now_iso: str, limit: int = 20
    ) -> list[SegmentRecord]:
        with self._read() as conn:
            rows = conn.execute(
                """
                SELECT * FROM segments
                WHERE state='RECOGNIZED' OR (state='RETRY_WAIT' AND (next_attempt_at IS NULL OR next_attempt_at<=?))
                ORDER BY rowid
                LIMIT ?
                """,
                (now_iso, limit),
            ).fetchall()
        return [self._segment(row) for row in rows]

    def reserve_quota_attempt(
        self,
        *,
        attempt_id: str,
        segment_id: str | None,
        profile_id: str,
        text: str,
        cap_chars: int,
        consent: bool,
    ) -> int:
        """Atomically reserve quota for a non-segment attempt such as setup test."""

        if not consent:
            raise QuotaBlockedError("cloud_consent_disabled")
        now_dt = datetime.now(UTC)
        reserved_at = now_dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        since = (
            (now_dt - timedelta(days=31)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        )
        estimate = estimate_billable_chars(text)
        with self._tx() as conn:
            self._assert_clock_not_rolled_back(conn, reserved_at)
            meta = conn.execute(
                "SELECT value FROM meta WHERE key='provider_quota_exhausted'"
            ).fetchone()
            if meta and meta["value"] == "true":
                raise QuotaBlockedError("provider_quota_exhausted")
            usage = conn.execute(
                "SELECT COALESCE(SUM(charged_estimate_chars),0) AS used FROM quota_attempts WHERE reserved_at>=?",
                (since,),
            ).fetchone()["used"]
            if int(usage) + estimate > cap_chars:
                raise QuotaBlockedError("local_quota_cap_reached")
            conn.execute(
                """
                INSERT INTO quota_attempts(attempt_id,segment_id,profile_id,reserved_at,charged_estimate_chars,outcome,safe_status)
                VALUES(?,?,?,?,?,'RESERVED','reserved_before_send')
                """,
                (attempt_id, segment_id, profile_id, reserved_at, estimate),
            )
        return estimate

    def begin_translation(
        self,
        *,
        segment_id: str,
        attempt_id: str,
        profile_id: str,
        text: str,
        cap_chars: int,
        consent: bool,
        expected_generation: int,
    ) -> bool:
        """Atomically mark TRANSLATING and debit the rolling local ledger.

        The consent/cap/provider checks, state transition, and reservation are
        deliberately inside one immediate transaction. A crash after commit
        leaves both the durable lease marker and the non-refundable reservation.
        """

        if not consent:
            raise QuotaBlockedError("cloud_consent_disabled")
        now_dt = datetime.now(UTC)
        reserved_at = now_dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        since = (
            (now_dt - timedelta(days=31)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        )
        estimate = estimate_billable_chars(text)
        with self._tx() as conn:
            self._assert_clock_not_rolled_back(conn, reserved_at)
            meta = conn.execute(
                "SELECT value FROM meta WHERE key='provider_quota_exhausted'"
            ).fetchone()
            if meta and meta["value"] == "true":
                raise QuotaBlockedError("provider_quota_exhausted")
            usage = conn.execute(
                "SELECT COALESCE(SUM(charged_estimate_chars),0) AS used FROM quota_attempts WHERE reserved_at>=?",
                (since,),
            ).fetchone()["used"]
            if int(usage) + estimate > cap_chars:
                raise QuotaBlockedError("local_quota_cap_reached")
            row = conn.execute(
                """
                SELECT g.state, s.generation, g.source_text FROM segments g
                JOIN sessions s ON s.id=g.session_id
                WHERE g.id=?
                """,
                (segment_id,),
            ).fetchone()
            if (
                row is None
                or row["generation"] != expected_generation
                or row["state"] not in {"RECOGNIZED", "RETRY_WAIT"}
            ):
                return False
            cur = conn.execute(
                """
                UPDATE segments
                SET state='TRANSLATING', mt_provider=?, attempt_count=attempt_count+1,
                    next_attempt_at=NULL, error_code=NULL
                WHERE id=? AND state IN ('RECOGNIZED','RETRY_WAIT')
                """,
                (AZURE_PROVIDER_ID, segment_id),
            )
            if cur.rowcount != 1:
                return False
            conn.execute(
                """
                INSERT INTO quota_attempts(attempt_id,segment_id,profile_id,reserved_at,charged_estimate_chars,outcome,safe_status)
                VALUES(?,?,?,?,?,'RESERVED','reserved_before_send')
                """,
                (attempt_id, segment_id, profile_id, reserved_at, estimate),
            )
            return True

    def complete_identity(self, *, segment_id: str, expected_generation: int) -> bool:
        """Commit a source==target copy without network or quota debit."""

        with self._tx() as conn:
            row = conn.execute(
                """
                SELECT g.source_text, g.session_id, s.generation FROM segments g
                JOIN sessions s ON s.id=g.session_id
                WHERE g.id=?
                """,
                (segment_id,),
            ).fetchone()
            if (
                row is None
                or int(row["generation"]) != expected_generation
                or not row["source_text"]
            ):
                return False
            cur = conn.execute(
                """
                UPDATE segments
                SET state='COMPLETE', target_text=source_text, mt_provider='identity',
                    completed_at=?, next_attempt_at=NULL, error_code=NULL
                WHERE id=? AND state IN ('RECOGNIZED','RETRY_WAIT')
                """,
                (iso_now(), segment_id),
            )
            if cur.rowcount != 1:
                return False
            conn.execute(
                "UPDATE sessions SET projection_revision=projection_revision+1 WHERE id=?",
                (row["session_id"],),
            )
            return True

    def complete_translation(
        self,
        *,
        segment_id: str,
        attempt_id: str,
        target_text: str,
        provider: str,
        expected_generation: int,
    ) -> bool:
        if not target_text.strip():
            raise ValueError("target text must not be empty")
        with self._tx() as conn:
            row = conn.execute(
                "SELECT s.generation, g.session_id FROM segments g JOIN sessions s ON s.id=g.session_id WHERE g.id=?",
                (segment_id,),
            ).fetchone()
            if row is None or int(row["generation"]) != expected_generation:
                return False
            cur = conn.execute(
                """
                UPDATE segments
                SET state='COMPLETE', target_text=?, mt_provider=?, completed_at=?,
                    next_attempt_at=NULL, error_code=NULL
                WHERE id=? AND state='TRANSLATING'
                """,
                (target_text, provider, iso_now(), segment_id),
            )
            if cur.rowcount != 1:
                return False
            conn.execute(
                "UPDATE sessions SET projection_revision=projection_revision+1 WHERE id=?",
                (row["session_id"],),
            )
            conn.execute(
                "UPDATE quota_attempts SET outcome='SUCCESS', safe_status='success' WHERE attempt_id=?",
                (attempt_id,),
            )
            return True

    def fail_translation(
        self,
        *,
        segment_id: str,
        attempt_id: str,
        expected_generation: int,
        retry_at: str | None,
        error_code: str,
        outcome: str,
    ) -> bool:
        if outcome not in {"FAILED", "UNCERTAIN"}:
            raise ValueError("outcome must be FAILED or UNCERTAIN")
        terminal = retry_at is None
        new_state = SegmentState.MT_FAILED.value if terminal else SegmentState.RETRY_WAIT.value
        with self._tx() as conn:
            row = conn.execute(
                "SELECT s.generation FROM segments g JOIN sessions s ON s.id=g.session_id WHERE g.id=?",
                (segment_id,),
            ).fetchone()
            if row is None or int(row["generation"]) != expected_generation:
                return False
            cur = conn.execute(
                """
                UPDATE segments SET state=?, next_attempt_at=?, error_code=?
                WHERE id=? AND state='TRANSLATING'
                """,
                (new_state, retry_at, error_code, segment_id),
            )
            if cur.rowcount != 1:
                return False
            conn.execute(
                "UPDATE quota_attempts SET outcome=?, safe_status=? WHERE attempt_id=?",
                (outcome, error_code, attempt_id),
            )
            return True

    def retry_segment_now(self, segment_id: str) -> bool:
        with self._tx() as conn:
            cur = conn.execute(
                "UPDATE segments SET state='RECOGNIZED', next_attempt_at=NULL, error_code=NULL WHERE id=? AND state IN ('MT_FAILED','RETRY_WAIT')",
                (segment_id,),
            )
            return cur.rowcount == 1

    def set_segment_language_and_retry(self, segment_id: str, source_lang: str) -> bool:
        if source_lang not in SUPPORTED_LANGUAGES:
            raise ValueError("unsupported source language")
        with self._tx() as conn:
            cur = conn.execute(
                """
                UPDATE segments SET state='RECOGNIZED', source_lang=?, pending_pcm=NULL,
                    next_attempt_at=NULL, error_code=NULL
                WHERE id=? AND state='NEEDS_LANGUAGE' AND source_text IS NOT NULL
                """,
                (source_lang, segment_id),
            )
            return cur.rowcount == 1

    def complete_segments(self, session_id: str) -> list[SegmentRecord]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM segments WHERE session_id=? AND state='COMPLETE' ORDER BY sequence",
                (session_id,),
            ).fetchall()
        return [self._segment(row) for row in rows]

    def session_segments(self, session_id: str) -> list[SegmentRecord]:
        with self._read() as conn:
            rows = conn.execute(
                "SELECT * FROM segments WHERE session_id=? ORDER BY sequence", (session_id,)
            ).fetchall()
        return [self._segment(row) for row in rows]

    def session_events(self, session_id: str) -> list[sqlite3.Row]:
        with self._read() as conn:
            return conn.execute(
                "SELECT * FROM events WHERE session_id=? ORDER BY created_at, rowid", (session_id,)
            ).fetchall()

    def session_counts(self, session_id: str) -> dict[str, int]:
        counts = {state.value: 0 for state in SegmentState}
        with self._read() as conn:
            for row in conn.execute(
                "SELECT state, COUNT(*) AS n FROM segments WHERE session_id=? GROUP BY state",
                (session_id,),
            ):
                counts[row["state"]] = int(row["n"])
        counts["pending"] = (
            counts["CAPTURED"] + counts["RECOGNIZED"] + counts["TRANSLATING"] + counts["RETRY_WAIT"]
        )
        counts["failed"] = counts["MT_FAILED"] + counts["ASR_FAILED"] + counts["NEEDS_LANGUAGE"]
        with self._read() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM events WHERE session_id=? AND type LIKE '%gap%'",
                (session_id,),
            ).fetchone()
        counts["known_gaps"] = int(row["n"])
        return counts

    def quota_usage_since(self, since_iso: str) -> int:
        with self._read() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(charged_estimate_chars),0) AS used FROM quota_attempts WHERE reserved_at>=?",
                (since_iso,),
            ).fetchone()
        return int(row["used"])

    def insert_quota_attempt(
        self,
        *,
        attempt_id: str,
        segment_id: str | None,
        profile_id: str,
        charged_estimate_chars: int,
        reserved_at: str,
    ) -> None:
        if charged_estimate_chars < 0:
            raise ValueError("charged estimate must be non-negative")
        with self._tx() as conn:
            self._assert_clock_not_rolled_back(conn, reserved_at)
            conn.execute(
                """
                INSERT INTO quota_attempts(attempt_id,segment_id,profile_id,reserved_at,charged_estimate_chars,outcome,safe_status)
                VALUES(?,?,?,?,?,'RESERVED','reserved')
                """,
                (attempt_id, segment_id, profile_id, reserved_at, charged_estimate_chars),
            )

    def quota_attempt_outcome(self, attempt_id: str) -> str | None:
        with self._read() as conn:
            row = conn.execute(
                "SELECT outcome FROM quota_attempts WHERE attempt_id=?", (attempt_id,)
            ).fetchone()
        return str(row["outcome"]) if row else None

    def set_quota_outcome(self, attempt_id: str, outcome: str, safe_status: str) -> None:
        if outcome not in {"SUCCESS", "FAILED", "UNCERTAIN"}:
            raise ValueError("final quota outcome must be SUCCESS, FAILED, or UNCERTAIN")
        with self._tx() as conn:
            conn.execute(
                "UPDATE quota_attempts SET outcome=?, safe_status=? WHERE attempt_id=? AND outcome='RESERVED'",
                (outcome, safe_status[:300], attempt_id),
            )

    def provider_quota_exhausted(self) -> bool:
        return self._meta_get("provider_quota_exhausted") == "true"

    def set_provider_quota_exhausted(self, value: bool) -> None:
        self._meta_set("provider_quota_exhausted", "true" if value else "false")

    def _meta_get(self, key: str) -> str | None:
        with self._read() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def _meta_set(self, key: str, value: str) -> None:
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def storage_stats(self) -> StorageStats:
        db_bytes = self.path.stat().st_size if self.path.exists() else 0
        wal_path = self.path.with_name(self.path.name + "-wal")
        wal_bytes = wal_path.stat().st_size if wal_path.exists() else 0
        total = 0
        for item in self.data_dir.rglob("*"):
            if item.is_file():
                with suppress(OSError):
                    total += item.stat().st_size
        with self._read() as conn:
            row = conn.execute(
                "SELECT COALESCE(SUM(length(pending_pcm)),0) AS n FROM segments"
            ).fetchone()
        free = shutil.disk_usage(self.data_dir).free
        return StorageStats(
            db_bytes=db_bytes,
            wal_bytes=wal_bytes,
            pending_pcm_bytes=int(row["n"]),
            data_dir_bytes=total,
            free_bytes=free,
        )

    def export_snapshot(
        self, session_id: str
    ) -> tuple[SessionRecord | None, list[SegmentRecord], list[sqlite3.Row]]:
        conn = self._connect()
        try:
            conn.execute("BEGIN")
            srow = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
            rows = conn.execute(
                "SELECT * FROM segments WHERE session_id=? ORDER BY sequence", (session_id,)
            ).fetchall()
            events = conn.execute(
                "SELECT * FROM events WHERE session_id=? ORDER BY created_at,rowid", (session_id,)
            ).fetchall()
            conn.execute("COMMIT")
            return (
                self._session(srow) if srow else None,
                [self._segment(row) for row in rows],
                events,
            )
        finally:
            conn.close()

    def _assert_clock_not_rolled_back(self, conn: sqlite3.Connection, new_reserved_at: str) -> None:
        row = conn.execute("SELECT MAX(reserved_at) AS latest FROM quota_attempts").fetchone()
        latest = row["latest"] if row else None
        if latest and new_reserved_at < str(latest):
            raise RuntimeError("quota_ledger_clock_rollback")

    def _session(self, row: sqlite3.Row) -> SessionRecord:
        return SessionRecord(
            id=row["id"],
            title=row["title"],
            created_at=row["created_at"],
            ended_at=row["ended_at"],
            state=SessionState(row["state"]),
            target_lang=row["target_lang"],
            source_mode=row["source_mode"],
            profile_id=row["profile_id"],
            generation=int(row["generation"]),
            projection_revision=int(row["projection_revision"]),
        )

    def _segment(self, row: sqlite3.Row) -> SegmentRecord:
        pcm = row["pending_pcm"]
        return SegmentRecord(
            id=row["id"],
            session_id=row["session_id"],
            sequence=int(row["sequence"]),
            start_ms=int(row["start_ms"]),
            end_ms=int(row["end_ms"]),
            state=SegmentState(row["state"]),
            source_lang=row["source_lang"],
            source_text=row["source_text"],
            target_text=row["target_text"],
            pending_pcm=bytes(pcm) if pcm is not None else None,
            asr_model_revision=row["asr_model_revision"],
            mt_provider=row["mt_provider"],
            attempt_count=int(row["attempt_count"]),
            next_attempt_at=row["next_attempt_at"],
            error_code=row["error_code"],
            completed_at=row["completed_at"],
            speech_end_ms=row["speech_end_ms"],
        )
