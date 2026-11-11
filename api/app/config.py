"""Runtime settings, read once from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

AUTH_EMULATOR = "FIREBASE_AUTH_EMULATOR_HOST"
FIRESTORE_EMULATOR = "FIRESTORE_EMULATOR_HOST"
STORAGE_EMULATOR = "STORAGE_EMULATOR_HOST"


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    project_id: str | None
    storage_bucket: str | None
    push_enabled: bool
    api_docs: bool
    using_emulators: bool


@lru_cache(maxsize=1)
def settings() -> Settings:
    project_id = os.environ.get("CRUSH_PROJECT_ID") or os.environ.get("GOOGLE_CLOUD_PROJECT")
    emulated = [name for name in (AUTH_EMULATOR, FIRESTORE_EMULATOR, STORAGE_EMULATOR) if os.environ.get(name)]

    if emulated:
        # The Auth emulator accepts unsigned tokens, so emulator mode must never touch real data.
        if os.environ.get("K_SERVICE") or os.environ.get("CLOUD_RUN_JOB"):
            raise RuntimeError(f"Emulator variables are set on Cloud Run: {', '.join(emulated)}")
        if not (os.environ.get(AUTH_EMULATOR) and os.environ.get(FIRESTORE_EMULATOR)):
            raise RuntimeError(f"Set both {AUTH_EMULATOR} and {FIRESTORE_EMULATOR}, or neither.")
        if not (project_id or "").startswith("demo-"):
            raise RuntimeError("Emulator mode needs a demo- project ID, for example CRUSH_PROJECT_ID=demo-crush.")

    return Settings(
        project_id=project_id,
        storage_bucket=os.environ.get("CRUSH_STORAGE_BUCKET"),
        push_enabled=_flag("CRUSH_PUSH_ENABLED"),
        api_docs=_flag("CRUSH_API_DOCS"),
        using_emulators=bool(emulated),
    )
