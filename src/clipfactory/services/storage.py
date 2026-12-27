"""Cloudflare R2 (S3-compatible) storage for public video URLs (Instagram needs one)."""
from __future__ import annotations

import os
from pathlib import Path

from ..context import Ctx


class Storage:
    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.account = os.environ.get("R2_ACCOUNT_ID", "")
        self.bucket = os.environ.get("R2_BUCKET", "clipfactory")
        self.public = os.environ.get("R2_PUBLIC_BASE_URL", "").rstrip("/")
        self._s3 = None

    def configured(self) -> bool:
        return bool(self.account and os.environ.get("R2_ACCESS_KEY_ID") and os.environ.get("R2_SECRET_ACCESS_KEY"))

    @property
    def s3(self):
        if self._s3 is None:
            import boto3
            self._s3 = boto3.client(
                "s3", endpoint_url=f"https://{self.account}.r2.cloudflarestorage.com",
                aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
        return self._s3

    def put(self, local: Path, key: str) -> str:
        if self.ctx.dry_run or not self.configured():
            return Path(local).resolve().as_uri()
        ctype = "video/mp4" if str(local).endswith(".mp4") else "image/jpeg"
        self.s3.upload_file(str(local), self.bucket, key, ExtraArgs={"ContentType": ctype})
        if self.public:
            return f"{self.public}/{key}"
        return self.s3.generate_presigned_url("get_object", Params={"Bucket": self.bucket, "Key": key},
                                              ExpiresIn=86400)

    def delete(self, key: str) -> None:
        if self.ctx.dry_run or not self.configured():
            return
        self.s3.delete_object(Bucket=self.bucket, Key=key)
