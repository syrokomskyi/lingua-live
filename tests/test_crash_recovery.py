from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import uuid

from lingualive.contracts import SegmentState
from lingualive.quota import estimate_billable_chars
from lingualive.storage import Storage


def run_hard_exit_script(tmp_path, body: str):
    script = tmp_path / "crash_child.py"
    script_text = (
        "import os\n"
        "from pathlib import Path\n"
        "from lingualive.storage import Storage\n"
        f"storage = Storage(Path({str(tmp_path)!r}))\n"
        + textwrap.dedent(body)
        + "storage.close()\n"
        + "os._exit(0)\n"
    )
    script.write_text(script_text, encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, str(script)], cwd=os.getcwd(), capture_output=True, text=True, timeout=20
    )
    assert completed.returncode == 0, completed.stderr


def test_kill_after_captured_preserves_pcm_for_startup_recovery(tmp_path):
    run_hard_exit_script(
        tmp_path,
        """
        sid=storage.create_session(title='crash',target_lang='de',source_mode='en',profile_id='p')
        storage.add_captured_segment(session_id=sid,start_ms=0,end_ms=100,pcm16le=b'\\x01'*320)
        """,
    )
    storage = Storage(tmp_path)
    storage.recover_startup()
    segments = storage.session_segments(storage.list_sessions()[0].id)
    assert len(segments) == 1
    assert segments[0].state == SegmentState.CAPTURED
    assert segments[0].pending_pcm == b"\x01" * 320
    storage.close()


def test_kill_after_reservation_restores_recognized_without_refund(tmp_path):
    attempt = str(uuid.uuid4())
    run_hard_exit_script(
        tmp_path,
        f"""
        sid=storage.create_session(title='crash',target_lang='de',source_mode='en',profile_id='p')
        gid,_=storage.add_captured_segment(session_id=sid,start_ms=0,end_ms=100,pcm16le=b'\\x01'*320)
        assert storage.complete_asr_recognized(segment_id=gid,text='hello',source_lang='en',model_revision='test')
        assert storage.begin_translation(segment_id=gid,attempt_id={attempt!r},profile_id='p',text='hello',cap_chars=100,consent=True,expected_generation=1)
        """,
    )
    storage = Storage(tmp_path)
    storage.recover_startup()
    segment = storage.session_segments(storage.list_sessions()[0].id)[0]
    assert segment.state == SegmentState.RECOGNIZED
    assert storage.quota_attempt_outcome(attempt) == "RESERVED"
    assert storage.quota_usage_since("2000-01-01T00:00:00Z") == estimate_billable_chars("hello")
    storage.close()


def test_kill_after_complete_does_not_duplicate_or_reopen_segment(tmp_path):
    attempt = str(uuid.uuid4())
    run_hard_exit_script(
        tmp_path,
        f"""
        sid=storage.create_session(title='crash',target_lang='de',source_mode='en',profile_id='p')
        gid,_=storage.add_captured_segment(session_id=sid,start_ms=0,end_ms=100,pcm16le=b'\\x01'*320)
        assert storage.complete_asr_recognized(segment_id=gid,text='hello',source_lang='en',model_revision='test')
        assert storage.begin_translation(segment_id=gid,attempt_id={attempt!r},profile_id='p',text='hello',cap_chars=100,consent=True,expected_generation=1)
        assert storage.complete_translation(segment_id=gid,attempt_id={attempt!r},target_text='hallo',provider='azure-translator-v3',expected_generation=1)
        """,
    )
    storage = Storage(tmp_path)
    storage.recover_startup()
    segments = storage.session_segments(storage.list_sessions()[0].id)
    assert len(segments) == 1
    assert segments[0].state == SegmentState.COMPLETE
    assert segments[0].target_text == "hallo"
    assert segments[0].pending_pcm is None
    assert not storage.complete_translation(
        segment_id=segments[0].id,
        attempt_id=attempt,
        target_text="duplicate",
        provider="azure-translator-v3",
        expected_generation=1,
    )
    storage.close()
