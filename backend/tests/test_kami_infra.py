"""Kami infra: S3 chunked publish, perception async job, frame cap."""
import asyncio
import uuid
from app.core.config import settings
from app.services import chunked_upload
from app.models import MediaType

def test_perception_frame_cap_raised():
    assert settings.PERCEPTION_MAX_FRAMES >= 900

def test_chunked_upload_publishes_to_s3(monkeypatch, tmp_path):
    monkeypatch.setenv("MEDIA_STORAGE_ROOT", str(tmp_path))
    from app.services.storage import LocalStorageService
    monkeypatch.setattr(chunked_upload, "LocalStorageService", LocalStorageService, raising=False)
    saved = {}
    class FakeS3:
        def save(self, key, fh):
            saved[key] = fh.read()
            return key
    monkeypatch.setattr(chunked_upload, "get_storage_service", lambda: FakeS3())
    pid = uuid.uuid4()
    state = chunked_upload.init_upload(pid, filename="clip.mp4", media_type=MediaType.VIDEO, mime_type="video/mp4", total_size=16)
    asyncio.run(chunked_upload.append_chunk(pid, state["upload_id"], offset=0, data=b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00"))
    class FakeDB:
        async def get(self, *a):
            return None
        def add(self, obj):
            obj.id = uuid.uuid4()
            self.obj = obj
        async def commit(self): pass
        async def refresh(self, obj): pass
    media = asyncio.run(chunked_upload.complete_upload(FakeDB(), pid, state["upload_id"]))
    assert list(saved.values()) == [b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00"]
    assert media.storage_key in saved

def test_perception_job_registry_shape():
    from app.api import perception
    assert isinstance(perception._perception_jobs, dict)
    assert perception.PerceptionRunRequest(background=True).background is True
