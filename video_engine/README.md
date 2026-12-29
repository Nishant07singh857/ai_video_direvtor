# Video Engine

Standalone FFmpeg compiler/renderer used by the backend via PYTHONPATH
(repo root on sys.path; see `docker/Dockerfile.backend` and CI). It is
not currently published/installed as a separate distribution; runtime
deps (numpy, opencv-python-headless, pillow, faster-whisper) are pinned
in `../backend/requirements.txt`.
