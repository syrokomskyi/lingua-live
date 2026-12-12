"""Automatic transcript projection and manual exports."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path

from .config import atomic_write_json, os_replace_with_retry
from .contracts import SegmentState
from .quota import iso_now
from .storage import Storage


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os_replace_with_retry(temp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        raise


def srt_time(ms: int) -> str:
    hours = ms // 3_600_000
    ms %= 3_600_000
    minutes = ms // 60_000
    ms %= 60_000
    seconds = ms // 1000
    millis = ms % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


class ProjectionService:
    def __init__(self, storage: Storage):
        self.storage = storage

    def session_dir(self, session_id: str) -> Path:
        return self.storage.data_dir / "sessions" / session_id

    def transcript_path(self, session_id: str, target_lang: str) -> Path:
        return self.session_dir(session_id) / f"transcript.{target_lang}.txt"

    def rebuild_session(self, session_id: str) -> tuple[Path | None, Path | None, bool]:
        """Rebuild automatic TXT and status.json atomically.

        Returns `(transcript_path, status_path, exported)`. A locked output file
        leaves SQLite intact and returns `exported=False`; callers surface an
        export error rather than hiding it.
        """

        session = self.storage.get_session(session_id)
        if session is None:
            return None, None, False
        complete = self.storage.complete_segments(session_id)
        transcript = "".join((segment.target_text or "").strip() + "\n\n" for segment in complete)
        transcript_path = self.transcript_path(session_id, session.target_lang)
        status_path = self.session_dir(session_id) / "status.json"
        counts = self.storage.session_counts(session_id)
        status = {
            "session_id": session_id,
            "target_lang": session.target_lang,
            "revision": session.projection_revision + 1,
            "complete": counts["COMPLETE"],
            "pending": counts["pending"],
            "failed": counts["failed"],
            "no_speech": counts["NO_SPEECH"],
            "known_gaps": counts["known_gaps"],
            "interrupted": session.state.value == "INTERRUPTED",
            "generated_at": iso_now(),
        }
        try:
            atomic_write_text(transcript_path, transcript)
            atomic_write_json(status_path, status)
            self.storage.set_projection_revision(session_id, session.projection_revision + 1)
            return transcript_path, status_path, True
        except OSError:
            return transcript_path, status_path, False


def rebuild_interrupted_projections(storage: Storage) -> int:
    """Reproject interrupted sessions that have completed segments.

    Projection is eventually consistent only while the process is alive: a
    completion committed inside the shutdown or crash window may never reach
    the transcript files, and nothing else retriggers those rebuilds. Startup
    recovery makes the projection stream self-healing. Interrupted sessions
    never accept new work, so one rebuild per startup converges them.
    """

    projection = ProjectionService(storage)
    rebuilt = 0
    for session in storage.list_sessions():
        if session.state.value != "INTERRUPTED":
            continue
        if storage.session_counts(session.id)["COMPLETE"] == 0:
            continue
        _, _, exported = projection.rebuild_session(session.id)
        rebuilt += int(exported)
    return rebuilt


def _select_text(segment, mode: str) -> str:
    source = (segment.source_text or "").strip()
    target = (segment.target_text or "").strip()
    if mode == "source":
        return source
    if mode == "target":
        return target
    if source and target and source != target:
        return f"{source}\n{target}"
    return target or source


def export_session(
    storage: Storage,
    *,
    session_id: str,
    destination: Path,
    fmt: str,
    mode: str,
    include_partial_warning: bool = True,
) -> Path:
    """Write a manual export from one consistent read snapshot."""

    if fmt not in {"txt", "md", "srt", "json"}:
        raise ValueError("export format must be txt, md, srt, or json")
    if mode not in {"target", "source", "bilingual"}:
        raise ValueError("export mode must be target, source, or bilingual")
    session, segments, events = storage.export_snapshot(session_id)
    if session is None:
        raise FileNotFoundError("session not found")
    complete = [segment for segment in segments if segment.state == SegmentState.COMPLETE]
    pending = sum(
        1
        for segment in segments
        if segment.state
        in {
            SegmentState.CAPTURED,
            SegmentState.RECOGNIZED,
            SegmentState.TRANSLATING,
            SegmentState.RETRY_WAIT,
            SegmentState.NEEDS_LANGUAGE,
        }
    )
    failed = sum(
        1
        for segment in segments
        if segment.state in {SegmentState.MT_FAILED, SegmentState.ASR_FAILED}
    )
    gaps = [
        dict(
            type=row["type"],
            start_ms=row["start_ms"],
            end_ms=row["end_ms"],
            detail=row["safe_detail"],
        )
        for row in events
        if "gap" in row["type"]
    ]
    warning = (
        "WARNING: session export is incomplete; pending/failed/gaps may exist.\n\n"
        if include_partial_warning and (pending or failed or gaps)
        else ""
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    path = destination / f"transcript.{session.target_lang}.{mode}.{fmt}"
    if fmt == "txt":
        body = warning + "".join(
            _select_text(segment, mode) + "\n\n"
            for segment in complete
            if _select_text(segment, mode)
        )
    elif fmt == "md":
        lines = [warning + f"# {session.title}\n"]
        for segment in complete:
            text = _select_text(segment, mode)
            if text:
                lines.append(
                    f"## {segment.sequence} — {segment.start_ms}–{segment.end_ms} ms\n\n{text}\n"
                )
        body = "\n".join(lines)
    elif fmt == "srt":
        blocks = []
        index = 1
        for segment in complete:
            text = _select_text(segment, mode)
            if not text:
                continue
            blocks.append(
                f"{index}\n{srt_time(segment.start_ms)} --> {srt_time(segment.end_ms)}\n{text}\n"
            )
            index += 1
        body = "\n".join(blocks)
    else:
        body = json.dumps(
            {
                "session": {
                    "id": session.id,
                    "title": session.title,
                    "created_at": session.created_at,
                    "ended_at": session.ended_at,
                    "state": session.state.value,
                    "target_lang": session.target_lang,
                    "source_mode": session.source_mode,
                },
                "warning": bool(warning),
                "pending": pending,
                "failed": failed,
                "gaps": gaps,
                "segments": [
                    {
                        "sequence": segment.sequence,
                        "start_ms": segment.start_ms,
                        "end_ms": segment.end_ms,
                        "state": segment.state.value,
                        "source_lang": segment.source_lang,
                        "source_text": segment.source_text,
                        "target_text": segment.target_text,
                        "provider": segment.mt_provider,
                        "completed_at": segment.completed_at,
                    }
                    for segment in segments
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    atomic_write_text(path, body)
    return path
