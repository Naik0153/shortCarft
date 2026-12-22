import os
from pathlib import Path
from typing import Optional, Tuple

import boto3
from botocore.config import Config

R2_ACCOUNT_ID = os.getenv("R2_ACCOUNT_ID", "").strip()
R2_ACCESS_KEY_ID = os.getenv("R2_ACCESS_KEY_ID", "").strip()
R2_SECRET_ACCESS_KEY = os.getenv("R2_SECRET_ACCESS_KEY", "").strip()
R2_BUCKET_NAME = os.getenv("R2_BUCKET_NAME", "shortcraft-media").strip()
R2_PUBLIC_URL = os.getenv("R2_PUBLIC_URL", "").strip().rstrip("/")


def is_r2_configured() -> bool:
    return bool(R2_ACCOUNT_ID and R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY and R2_BUCKET_NAME)


def _get_r2_client():
    endpoint_url = f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=R2_ACCESS_KEY_ID,
        aws_secret_access_key=R2_SECRET_ACCESS_KEY,
        config=Config(signature_version="s3v4"),
        region_name="auto",
    )


def upload_file_to_r2(
    local_path: Path,
    object_key: str,
    content_type: str = "application/octet-stream",
    local_fallback_url: Optional[str] = None,
) -> Tuple[Optional[str], str]:
    """Upload a local file to Cloudflare R2 if configured; otherwise return local URL."""
    if not is_r2_configured() or not local_path.exists():
        return None, (local_fallback_url or "")

    client = _get_r2_client()
    client.upload_file(
        str(local_path),
        R2_BUCKET_NAME,
        object_key,
        ExtraArgs={"ContentType": content_type},
    )

    if R2_PUBLIC_URL:
        url = f"{R2_PUBLIC_URL}/{object_key}"
    else:
        url = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": R2_BUCKET_NAME, "Key": object_key},
            ExpiresIn=86400 * 7,
        )
    return object_key, url
