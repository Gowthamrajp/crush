"""Per-member hourly limits, stored in one-hour counter documents that expire on their own."""

from __future__ import annotations

import time
from datetime import datetime, timezone

from fastapi import HTTPException, status
from google.cloud import firestore

from .. import store
from ..firebase import db

LIMITS = {
    "comment": 60,
    "encourage": 20,
    "react": 300,
    "report": 10,
    "clan_create": 5,
    "cover": 20,
    "join": 30,
}
WINDOW_SECONDS = 3600


def hit(uid: str, action: str) -> None:
    limit = LIMITS[action]
    bucket = int(time.time() // WINDOW_SECONDS)
    ref = store.rate_limits().document(f"{uid}_{action}_{bucket}")
    expires = datetime.fromtimestamp((bucket + 2) * WINDOW_SECONDS, tz=timezone.utc)

    @firestore.transactional
    def take(tx) -> bool:
        snap = ref.get(transaction=tx)
        count = int(snap.get("count")) if snap.exists else 0
        if count >= limit:
            return False
        tx.set(ref, {"user_id": uid, "count": count + 1, "expires_at": expires})
        return True

    if not take(db().transaction()):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "That's a lot in one hour. Take a breather and try again later.")
