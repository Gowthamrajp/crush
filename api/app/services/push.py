"""Web push through Firebase Cloud Messaging.

Messages are data-only. The app's service worker shows them, so the payload format is ours.
Nothing is sent during the recipient's quiet hours (22:00 to 07:00 local time).
"""

from __future__ import annotations

import hashlib
import logging

from firebase_admin import exceptions as fb_exceptions
from firebase_admin import messaging

from .. import days, store
from ..config import settings
from ..firebase import app

log = logging.getLogger("crush.push")
_DEAD_TOKEN_ERRORS = (messaging.UnregisteredError, messaging.SenderIdMismatchError, fb_exceptions.InvalidArgumentError)


def token_id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def send(uid: str, *, title: str, body: str, link: str, tag: str, kind: str) -> None:
    """Send a push to every device of one member. `kind` is "cheers" or "reminder"."""
    if not settings().push_enabled:
        return
    snap = store.user_ref(uid).get()
    if not snap.exists:
        return
    profile = snap.to_dict() or {}
    if kind == "cheers" and not profile.get("cheers_push", True):
        return
    if days.in_quiet_hours(profile.get("timezone") or "UTC"):
        return

    token_snaps = list(store.push_tokens(uid).stream())
    tokens = [s.get("token") for s in token_snaps if s.get("token")]
    if not tokens:
        return

    message = messaging.MulticastMessage(
        tokens=tokens,
        data={"title": title, "body": body, "link": link, "tag": tag},
        webpush=messaging.WebpushConfig(headers={"Urgency": "normal", "TTL": "21600"}),
    )
    try:
        response = messaging.send_each_for_multicast(message, app=app())
    except fb_exceptions.FirebaseError:
        log.warning("push send failed for a member")
        return
    for token, result in zip(tokens, response.responses):
        if not result.success and isinstance(result.exception, _DEAD_TOKEN_ERRORS):
            store.push_tokens(uid).document(token_id(token)).delete()
