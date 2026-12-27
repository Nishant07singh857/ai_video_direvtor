#!/usr/bin/env python3
"""Download a pinned YOLO ONNX model for perception (explicit opt-in).

Perception never downloads model weights implicitly.  Run this once:

    pip install -r backend/requirements-perception.txt   # onnxruntime
    python scripts/download_perception_model.py          # yolov10n, ~9.4MB

The file lands in ``./models/yolov10n.onnx`` -- one of the conventional
locations ``resolve_onnx_model_path()`` searches -- and its SHA-256 is
verified against the pinned value below before it is kept.  A mismatch
deletes the download and fails; a partial file is never left in place.

Provenance (honest): official Ultralytics HF repos ship only .pt weights
(torch route), so these are community ONNX exports, live-proven
2026-12-23 (CPU 0.10-0.27s/frame, cartoon characters detected as COCO
"teddy bear" 0.65-0.87).  Generic COCO classes only -- no named
character recognition.  ``--check`` reports status without downloading.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

MODELS = {
    "yolov10n": {
        "url": "https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx",
        "filename": "yolov10n.onnx",
        "sha256": "a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b",
        "size": 9386116,
        "note": "YOLOv10n NMS-free export [1,300,6]; smallest, default.",
    },
    "yolov8n": {
        "url": "https://huggingface.co/salim4n/yolov8n-detect-onnx/resolve/main/yolov8n-onnx-web/yolov8n.onnx",
        "filename": "yolov8n.onnx",
        "sha256": "162ec5e9d2886fc411e4b81811c731e81a72c8f85571de1e0ab040833d92d4f2",
        "size": 12823637,
        "note": "YOLOv8n export [1,84,8400]; NMS applied by the detector.",
    },
}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_status(dest_dir: Path) -> list[dict]:
    """Per-model presence/hash status; never downloads."""
    out = []
    for name, spec in MODELS.items():
        path = dest_dir / spec["filename"]
        present = path.is_file()
        out.append({
            "model": name, "path": str(path), "present": present,
            "sha256_ok": bool(present and sha256_of(path) == spec["sha256"]),
            "size": path.stat().st_size if present else None,
        })
    return out


def download(model: str, dest_dir: Path, *, force: bool = False) -> Path:
    spec = MODELS[model]
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / spec["filename"]
    if dest.is_file() and not force:
        if sha256_of(dest) == spec["sha256"]:
            print(f"already present + sha256 ok: {dest}")
            return dest
        raise SystemExit(
            f"{dest} exists but sha256 mismatch (corrupt or different "
            "model). Re-run with --force to replace it.")
    part = dest.with_suffix(dest.suffix + ".part")
    print(f"downloading {model} ({spec['size'] / 1e6:.1f}MB) from {spec['url']}")
    try:
        urllib.request.urlretrieve(spec["url"], part)  # noqa: S310 (pinned URL)
        actual = sha256_of(part)
        if actual != spec["sha256"]:
            part.unlink(missing_ok=True)
            raise SystemExit(
                f"sha256 mismatch for {model}: got {actual}, expected "
                f"{spec['sha256']}. Download deleted, nothing kept.")
        part.replace(dest)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    print(f"ok: {dest} ({dest.stat().st_size} bytes, sha256 verified)")
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model", choices=sorted(MODELS), default="yolov10n")
    parser.add_argument("--dest", default="models",
                        help="directory (default ./models, auto-discovered)")
    parser.add_argument("--force", action="store_true",
                        help="replace an existing file even if hash differs")
    parser.add_argument("--check", action="store_true",
                        help="report status only; download nothing")
    args = parser.parse_args(argv)
    dest_dir = Path(args.dest).expanduser()

    if args.check:
        for row in model_status(dest_dir):
            state = ("present, sha256 ok" if row["sha256_ok"]
                     else "present, sha256 MISMATCH" if row["present"]
                     else "missing")
            print(f"{row['model']}: {state} ({row['path']})")
        return 0

    dest = download(args.model, dest_dir, force=args.force)
    print("\nPerception ab is model ko use karega. Config (optional, "
          "./models auto-discovered hai):")
    print("  PERCEPTION_ENABLED=true")
    print("  PERCEPTION_YOLO_BACKEND=onnx")
    print(f"  PERCEPTION_YOLO_ONNX_MODEL={dest.resolve()}")
    print("Deps: pip install -r backend/requirements-perception.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
