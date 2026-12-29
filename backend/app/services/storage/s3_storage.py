"""S3-compatible object storage backend."""

from __future__ import annotations

import io
import os
from typing import BinaryIO, Optional

import boto3
from botocore.exceptions import ClientError


class S3StorageService:
    """S3 object storage implementation for production deployments."""

    def __init__(self):
        self.bucket_name = os.getenv("AWS_S3_BUCKET") or os.getenv("S3_BUCKET")
        if not self.bucket_name:
            # No silent default bucket: writing to a guessed bucket is
            # worse than failing fast.
            raise RuntimeError("S3 bucket is not configured (set S3_BUCKET)")
        endpoint_url = os.getenv("S3_ENDPOINT") or None
        self.s3_client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID") or os.getenv("S3_ACCESS_KEY"),
            aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY") or os.getenv("S3_SECRET_KEY"),
            region_name=os.getenv("AWS_REGION", "us-east-1"),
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
