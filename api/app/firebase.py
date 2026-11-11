"""Firebase Admin SDK setup.

On Cloud Run the SDK uses the service's Application Default Credentials. With the local
emulators it uses anonymous credentials, which the emulators accept.
"""

from __future__ import annotations

from functools import lru_cache

import firebase_admin
from firebase_admin import credentials, firestore, storage
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore import Client

from .config import settings


class _EmulatorCredential(credentials.Base):
    def get_credential(self):
        return AnonymousCredentials()


@lru_cache(maxsize=1)
def app() -> firebase_admin.App:
    s = settings()
    options: dict[str, str] = {}
    if s.project_id:
        options["projectId"] = s.project_id
    if s.storage_bucket:
        options["storageBucket"] = s.storage_bucket
    credential = _EmulatorCredential() if s.using_emulators else credentials.ApplicationDefault()
    return firebase_admin.initialize_app(credential, options)


def db() -> Client:
    return firestore.client(app())


def bucket():
    return storage.bucket(app=app())
