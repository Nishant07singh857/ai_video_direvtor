"""S3-compatible object storage backend."""

from __future__ import annotations

import io
from typing import BinaryIO, Optional

import boto3
from botocore.exceptions import ClientError

from app.core.config import settings


class S3StorageService:
    """S3 object storage implementation for production deployments."""

    def __init__(self):
        # Settings is the single config system (S3_*); the old AWS_* env
        # aliases and hardcoded default bucket are gone -- a misconfigured
        # deploy must fail loudly, not silently target a guessed bucket.
        if not settings.S3_BUCKET:
            raise RuntimeError(
                "STORAGE_PROVIDER=s3 requires S3_BUCKET (no default bucket)")
        self.bucket_name = settings.S3_BUCKET
        self.s3_client = boto3.client(
            "s3",
            endpoint_url=settings.S3_ENDPOINT or None,
            aws_access_key_id=settings.S3_ACCESS_KEY,
            aws_secret_access_key=settings.S3_SECRET_KEY,
            region_name=settings.S3_REGION,
        )

    def save(self, key: str, content: BinaryIO) -> str:
        """Upload binary stream to S3 under ``key`` and return the key."""
        self.s3_client.upload_fileobj(content, self.bucket_name, key)
        return key

    def open(self, key: str) -> Optional[BinaryIO]:
        """Download object into an in-memory binary stream, or None if missing."""
        try:
            buf = io.BytesIO()
            self.s3_client.download_fileobj(self.bucket_name, key, buf)
            buf.seek(0)
            return buf
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {"404", "NoSuchKey"}:
                return None
            raise

    def delete(self, key: str) -> bool:
        """Delete an object from S3."""
        if not self.exists(key):
            return False
        self.s3_client.delete_object(Bucket=self.bucket_name, Key=key)
        return True

    def exists(self, key: str) -> bool:
        """Return True if object exists in bucket."""
        try:
            self.s3_client.head_object(Bucket=self.bucket_name, Key=key)
            return True
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise

    def get_path(self, key: str) -> str:
        raise NotImplementedError(
            "S3 storage has no local filesystem path; this code path "
            "requires local storage (STORAGE_PROVIDER=local)"
        )

    def get_url(self, key: str, expires_in: int = 3600) -> str:
        """Generate a time-limited presigned GET URL for the object."""
        return self.s3_client.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket_name, "Key": key},
            ExpiresIn=expires_in,
        )
