#!/usr/bin/env python3
"""Download a faster-whisper model for captions (explicit opt-in).

Transcription is OFF by default and never downloads implicitly.  Run:

    python scripts/download_whisper_model.py            # small (~244MB)
    python scripts/download_whisper_model.py --size tiny   # ~75MB, quick test

then set the printed env vars (TRANSCRIPTION_ENABLED=true +
TRANSCRIPTION_MODEL_SIZE=<downloaded dir>) and restart the backend.
Captions then come from real speech in uploaded footage; with no
transcript the auto-editor warns instead of inventing caption text.

Hindi note (live evidence 2026-12-23): tiny Hindi is garbled, base
gives right words in Urdu script (auto-normalized to Devanagari),
small/medium is the usable Hindi range -- hence small is the default.

``--check`` reports what is present without downloading anything.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.request
from pathlib import Path

# Systran faster-whisper conversions on Hugging Face.
SIZES = ("tiny", "base", "small", "medium", "large-v3")
REPO = "Systran/faster-whisper-{size}"
REQUIRED_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
# Pinned where live-proven (2026-12-23 download); other sizes print the
# computed hash so a re-download can be compared.
PINNED_SHA256 = {
    ("tiny", "model.bin"):
        "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1",
}
APPROX_MB = {"tiny": 75, "base": 145, "small": 244, "medium": 769,
             "large-v3": 1550}


def default_dest(size: str) -> Path:
    return Path.home() / ".cache" / "ai-video-director" / "whisper" / size


def model_status(dest: Path) -> dict:
    files = {name: (dest / name).is_file() for name in REQUIRED_FILES}
    return {"path": str(dest), "files": files, "complete": all(files.values())}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(size: str, dest: Path, *, force: bool = False) -> Path:
    if size not in SIZES:
        raise SystemExit(f"unknown size {size!r}; choose from {SIZES}")
    dest.mkdir(parents=True, exist_ok=True)
    repo = REPO.format(size=size)
    for name in REQUIRED_FILES:
        target = dest / name
        if target.is_file() and target.stat().st_size > 0 and not force:
            print(f"already present: {target}")
        else:
            url = f"https://huggingface.co/{repo}/resolve/main/{name}"
            part = target.with_suffix(target.suffix + ".part")
            print(f"downloading {name} from {url}")
            try:
                urllib.request.urlretrieve(url, part)  # noqa: S310 (pinned repo)
                part.replace(target)
            except BaseException:
                part.unlink(missing_ok=True)
                raise
        pinned = PINNED_SHA256.get((size, name))
        actual = _sha256(target)
        if pinned and actual != pinned:
            raise SystemExit(
                f"sha256 mismatch for {size}/{name}: got {actual}, "
                f"expected {pinned}. File kept for inspection at {target}; "
                "delete it and retry.")
        print(f"  {name}: {target.stat().st_size} bytes sha256={actual[:16]}…")
    status = model_status(dest)
    if not status["complete"]:
        raise SystemExit(f"incomplete model at {dest}: {status['files']}")
    return dest


def env_lines(dest: Path, size: str) -> list[str]:
    return [
        "TRANSCRIPTION_ENABLED=true",
        f"TRANSCRIPTION_MODEL_SIZE={dest.resolve()}",
        "# optional, Hindi footage ke liye: TRANSCRIPTION_LANGUAGE=hi",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--size", choices=SIZES,
                        default=os.getenv("TRANSCRIPTION_MODEL_SIZE", "small")
                        if os.getenv("TRANSCRIPTION_MODEL_SIZE", "small") in SIZES
                        else "small")
    parser.add_argument("--dest", default=None,
                        help="model directory (default ~/.cache/ai-video-director/whisper/<size>)")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--check", action="store_true",
                        help="report status only; download nothing")
    args = parser.parse_args(argv)
    dest = Path(args.dest).expanduser() if args.dest else default_dest(args.size)

    if args.check:
        status = model_status(dest)
        print(f"{args.size}: {'complete' if status['complete'] else 'missing/incomplete'} "
              f"at {status['path']} files={status['files']}")
        print("download: python scripts/download_whisper_model.py "
              f"--size {args.size}")
        return 0

    if args.size in ("tiny", "base"):
        print(f"note: {args.size} Hindi captions kamzor hain (tiny garbled, "
              "base Urdu-script); Hindi ke liye small/medium lo.")
    print(f"downloading faster-whisper {args.size} (~{APPROX_MB[args.size]}MB) -> {dest}")
    download(args.size, dest, force=args.force)
    print("\nCaptions on karne ke liye backend env me ye set karke restart karo:")
    for line in env_lines(dest, args.size):
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
