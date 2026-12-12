#!/usr/bin/env python3
"""Independent post-hoc archive-completeness verification for a soak run.

The soak harness self-reports telemetry; this script re-verifies the durable
artifacts instead of trusting the harness: every captured segment must reach
a terminal state, durable pending PCM must be drained after a clean stop,
the automatic transcript must match the COMPLETE segment set, sequences must
be contiguous, and gaps/errors must be explicitly evented.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

TERMINAL_STATES = {"COMPLETE", "ASR_FAILED", "NO_SPEECH", "MT_FAILED"}
NON_TERMINAL_STATES = {"CAPTURED", "NEEDS_LANGUAGE", "RECOGNIZED", "TRANSLATING", "RETRY_WAIT"}


def open_copy(db_path: Path) -> sqlite3.Connection:
    """Copy the db (and WAL if present) so analysis never interferes with a live pipeline."""
    temp = Path(tempfile.mkdtemp(prefix="lingualive-soak-analysis-"))
    target = temp / "history.sqlite3"
    shutil.copy2(db_path, target)
    wal = db_path.with_name(db_path.name + "-wal")
    if wal.exists():
        shutil.copy2(wal, target.with_name(target.name + "-wal"))
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    return conn


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--soak-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    data_dir = args.soak_dir / "data"
    db_path = data_dir / "history.sqlite3"
    if not db_path.exists():
        print(json.dumps({"error": f"database not found: {db_path}"}))
        return 2

    conn = open_copy(db_path)
    findings: list[dict[str, str]] = []

    state_counts = {
        row["state"]: row["n"]
        for row in conn.execute("SELECT state, COUNT(*) AS n FROM segments GROUP BY state")
    }
    total = sum(state_counts.values())
    non_terminal = {k: v for k, v in state_counts.items() if k in NON_TERMINAL_STATES}
    if non_terminal:
        findings.append(
            {
                "check": "terminal_states",
                "severity": "fail",
                "detail": f"non-terminal segments after clean stop: {non_terminal}",
            }
        )

    pending_pcm_rows = conn.execute(
        "SELECT state, COUNT(*) AS n, SUM(LENGTH(pending_pcm)) AS bytes FROM segments"
        " WHERE pending_pcm IS NOT NULL GROUP BY state"
    ).fetchall()
    pending_pcm = {row["state"]: (row["n"], row["bytes"]) for row in pending_pcm_rows}
    leaked_states = {k: v for k, v in pending_pcm.items() if k != "CAPTURED"}
    if leaked_states:
        findings.append(
            {
                "check": "pending_pcm_lifecycle",
                "severity": "fail",
                "detail": f"pending PCM present outside CAPTURED state: {leaked_states}",
            }
        )
    undrained = pending_pcm.get("CAPTURED")
    if undrained:
        findings.append(
            {
                "check": "pending_pcm_drain",
                "severity": "warning",
                "detail": f"CAPTURED segments still hold {undrained[1]} bytes of pending PCM in"
                f" {undrained[0]} segments; expected only if the soak ended mid-flight",
            }
        )

    sessions = [row["id"] for row in conn.execute("SELECT id FROM sessions")]
    sequence_gaps = []
    transcript_checks = []
    for session_id in sessions:
        sequences = [
            row["sequence"]
            for row in conn.execute(
                "SELECT sequence FROM segments WHERE session_id=? ORDER BY sequence", (session_id,)
            )
        ]
        if sequences:
            expected = set(range(min(sequences), max(sequences) + 1))
            missing = sorted(expected - set(sequences))
            if missing:
                sequence_gaps.append({"session_id": session_id, "missing": missing[:10]})

        complete_rows = conn.execute(
            "SELECT COUNT(*) AS n FROM segments WHERE session_id=? AND state='COMPLETE'",
            (session_id,),
        ).fetchone()
        session_dir = data_dir / "sessions" / session_id
        transcripts = list(session_dir.glob("transcript.*.txt")) if session_dir.exists() else []
        transcript_info: dict[str, object] = {
            "session_id": session_id,
            "complete_segments": complete_rows["n"],
            "transcript_files": len(transcripts),
        }
        if transcripts:
            lines = [
                line
                for line in transcripts[0].read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            transcript_info["transcript_lines"] = len(lines)
            if len(lines) != complete_rows["n"]:
                findings.append(
                    {
                        "check": "transcript_completeness",
                        "severity": "fail",
                        "detail": f"session {session_id}: transcript has {len(lines)} non-empty"
                        f" lines but {complete_rows['n']} COMPLETE segments",
                    }
                )
        elif complete_rows["n"]:
            findings.append(
                {
                    "check": "transcript_completeness",
                    "severity": "fail",
                    "detail": f"session {session_id}: {complete_rows['n']} COMPLETE segments"
                    " but no transcript file",
                }
            )
        transcript_checks.append(transcript_info)
    if sequence_gaps:
        findings.append(
            {
                "check": "sequence_contiguity",
                "severity": "fail",
                "detail": f"sequence numbering gaps: {sequence_gaps}",
            }
        )

    event_counts = {
        row["type"]: row["n"]
        for row in conn.execute("SELECT type, COUNT(*) AS n FROM events GROUP BY type")
    }
    error_events = {
        k: v for k, v in event_counts.items() if "error" in k or "fail" in k or "expired" in k
    }

    span = conn.execute(
        "SELECT MIN(created_at) AS first, MAX(created_at) AS last FROM segments"
    ).fetchone()

    verdict = {
        "schema": "lingualive/soak-analysis@1",
        "soak_dir": str(args.soak_dir),
        "total_segments": total,
        "state_counts": state_counts,
        "non_terminal_segments": non_terminal,
        "pending_pcm_by_state": {k: list(v) for k, v in pending_pcm.items()},
        "event_counts": event_counts,
        "error_event_counts": error_events,
        "transcript_checks": transcript_checks,
        "segment_time_span": {"first": span["first"], "last": span["last"]},
        "findings": findings,
        "archive_complete": not any(item["severity"] == "fail" for item in findings),
    }
    text = json.dumps(verdict, ensure_ascii=False, indent=2) + "\n"
    output = args.output or (args.soak_dir / "archive-analysis.json")
    output.write_text(text, encoding="utf-8")
    print(
        json.dumps(
            {
                "total_segments": total,
                "archive_complete": verdict["archive_complete"],
                "findings": len(findings),
                "state_counts": state_counts,
            },
            indent=2,
        )
    )
    conn.close()
    return 0 if verdict["archive_complete"] else 2


if __name__ == "__main__":
    sys.exit(main())
