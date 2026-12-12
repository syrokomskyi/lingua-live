#!/usr/bin/env python3
"""Download and verify immutable LinguaLive model artifacts.

Only URLs and hashes recorded in models.lock.json are used. Files are staged
inside the target artifact directory and atomically promoted after verification;
existing user data is never removed.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(path: Path) -> list[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("schema") != "lingualive/models-lock@1":
        raise ValueError("unsupported models.lock.json schema")
    return list(raw.get("artifacts", []))


def file_ok(path: Path, expected: dict) -> bool:
    return (
        path.exists()
        and path.stat().st_size == int(expected["size"])
        and sha256_file(path) == expected["sha256"].lower()
    )


def download_one(url: str, target: Path, expected: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".download", dir=target.parent
    )
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(url, timeout=60) as response:
            if response.status != 200:
                raise RuntimeError(f"download failed with HTTP {response.status}")
            shutil.copyfileobj(response, out, length=1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        if temp.stat().st_size != int(expected["size"]):
            raise RuntimeError(f"size mismatch for {target.name}")
        if sha256_file(temp) != expected["sha256"].lower():
            raise RuntimeError(f"sha256 mismatch for {target.name}")
        os.replace(temp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            temp.unlink()
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--manifest", type=Path, default=Path(__file__).resolve().parents[1] / "models.lock.json"
    )
    parser.add_argument(
        "--root",
        type=Path,
        required=True,
        help="model root (for example %%LOCALAPPDATA%%/LinguaLive/models)",
    )
    parser.add_argument("--artifact", action="append", help="artifact id to download; default all")
    parser.add_argument("--check", action="store_true", help="verify without downloading")
    args = parser.parse_args(argv)
    artifacts = load_manifest(args.manifest)
    wanted = set(args.artifact or [item["id"] for item in artifacts])
    failures: list[str] = []
    downloaded = 0
    verified = 0
    for artifact in artifacts:
        if artifact["id"] not in wanted:
            continue
        for expected in artifact.get("files", []):
            target = args.root / artifact["id"] / expected["path"]
            if file_ok(target, expected):
                verified += 1
                continue
            if args.check:
                failures.append(f"missing or invalid {artifact['id']}/{expected['path']}")
                continue
            print(
                f"download {artifact['id']}/{expected['path']} ({int(expected['size']) / 1024 / 1024:.1f} MiB)"
            )
            try:
                download_one(expected["url"], target, expected)
                downloaded += 1
                verified += 1
            except Exception as exc:
                failures.append(f"{artifact['id']}/{expected['path']}: {exc}")
    if failures:
        for failure in failures:
            print(f"ERROR {failure}", file=sys.stderr)
        return 1
    print(f"model artifacts verified: {verified} file(s), downloaded: {downloaded}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
