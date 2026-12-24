"""Private Cloudflare R2 storage over the S3 API."""

import asyncio
import re

from boto3.session import Session
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from portal.config import Configuration, settings
from portal.domain.content.ports import FileStorageError


class R2Storage:
    storage_name = "r2"
    cache_signed_urls = False
    region = "auto"

    def __init__(self, config: Configuration = settings, *, feedback: bool = False):
        self.bucket = config.R2_BUCKET
        files = config.R2_FILES_PREFIX.removesuffix("/")
        reports = config.R2_FEEDBACK_PREFIX.removesuffix("/")
        if not all(re.fullmatch(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*", prefix) for prefix in (files, reports)):
            raise FileStorageError("Invalid R2 prefix")
        if (files + "/").startswith(reports + "/") or (reports + "/").startswith(files + "/"):
            raise FileStorageError("Overlapping R2 prefixes")
        self.blob_prefix = reports if feedback else files
        access = config.R2_ACCESS_KEY_ID.get_secret_value().strip()
        secret = config.R2_SECRET_ACCESS_KEY.get_secret_value().strip()
        if not (access and secret and self.bucket):
            raise FileStorageError("Incomplete R2 configuration")
        if not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)?\.r2\.cloudflarestorage\.com/?", config.R2_ENDPOINT_URL):
            raise FileStorageError("Invalid R2 endpoint")
        self._client = Session().client(
            "s3",
            endpoint_url=config.R2_ENDPOINT_URL.rstrip("/"),
            aws_access_key_id=access,
            aws_secret_access_key=secret,
            region_name=self.region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}, request_checksum_calculation="when_required"),
        )

    def _validate_key(self, key: str) -> None:
        if not key.startswith(self.blob_prefix + "/") or any(part in ("", ".", "..") for part in key.split("/")) or "\\" in key:
            raise FileStorageError("Invalid R2 object key")

    async def put_object(self, *, key: str, body: bytes, content_type: str, metadata: dict[str, str], cache_control: str | None = None) -> None:
        self._validate_key(key)
        try:
            await asyncio.to_thread(
                self._client.put_object, Bucket=self.bucket, Key=key, Body=body, ContentType=content_type, Metadata=metadata, CacheControl="private, no-store"
            )
        except BotoCoreError, ClientError:
            raise FileStorageError("R2 upload failed") from None

    async def generate_signed_read_url(self, *, key: str, bucket: str | None = None, expiry_seconds: int = 300) -> str:
        self._validate_key(key)
        if (bucket is not None and bucket != self.bucket) or expiry_seconds <= 0:
            raise FileStorageError("Invalid R2 read request")
        try:
            return await asyncio.to_thread(
                self._client.generate_presigned_url, "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=min(expiry_seconds, 300)
            )
        except BotoCoreError, ClientError:
            raise FileStorageError("R2 signing failed") from None

    async def delete_objects(self, keys: list[str]) -> list[str]:
        for key in keys:
            self._validate_key(key)
        deleted = []
        for key in keys:
            try:
                await asyncio.to_thread(self._client.delete_object, Bucket=self.bucket, Key=key)
            except BotoCoreError, ClientError:
                continue
            deleted.append(key)
        return deleted
