"""Clan cover photos, stored in Cloud Storage for Firebase.

Uploads go through the API so every image is decoded, resized, and re-encoded as JPEG. That
drops EXIF data such as GPS location and rejects files that only pretend to be images.
Storage rules deny all client access; covers are served through download-token URLs.
"""

from __future__ import annotations

import io
import os
import uuid
from urllib.parse import quote

from fastapi import HTTPException, status
from PIL import Image, ImageOps, UnidentifiedImageError

from ..firebase import bucket

MAX_BYTES = 6 * 1024 * 1024
MAX_SIDE = 1200
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
Image.MAX_IMAGE_PIXELS = 40_000_000  # refuse decompression bombs


def process(data: bytes) -> bytes:
    if len(data) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Pick a photo under 6 MB.")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = probe.format
            probe.verify()
        if fmt not in ALLOWED_FORMATS:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Use a JPEG, PNG, or WebP photo.")
        with Image.open(io.BytesIO(data)) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            image.save(out, "JPEG", quality=82, optimize=True)
            return out.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "That file isn't a photo CRUSH can use.")


def _download_url(bucket_name: str, path: str, token: str) -> str:
    emulator = os.environ.get("STORAGE_EMULATOR_HOST")
    if emulator:
        base = emulator if emulator.startswith("http") else f"http://{emulator}"
    else:
        base = "https://firebasestorage.googleapis.com"
    return f"{base.rstrip('/')}/v0/b/{bucket_name}/o/{quote(path, safe='')}?alt=media&token={token}"


def upload(clan_id: str, jpeg: bytes) -> tuple[str, str]:
    """Store a processed cover. Returns (path, download_url)."""
    target = bucket()
    path = f"clan-covers/{clan_id}/{uuid.uuid4().hex}.jpg"
    token = str(uuid.uuid4())
    blob = target.blob(path)
    blob.metadata = {"firebaseStorageDownloadTokens": token}
    blob.cache_control = "public, max-age=31536000, immutable"
    blob.upload_from_string(jpeg, content_type="image/jpeg")
    return path, _download_url(target.name, path, token)
