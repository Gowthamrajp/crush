"""In-app notifications. Each one points at a feed item and expires with it.

Reactions and comments on the same item are grouped into one notification per type, so
"Priya and 2 others cheered your day" is a single entry.
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import BackgroundTasks
from google.cloud import firestore

from .. import days, store
from . import push

PUSH_GAP = timedelta(minutes=10)


def _link(clan_id: str, item_id: str) -> str:
    return f"/clan/{clan_id}?item={item_id}"


def notify(
    tasks: BackgroundTasks,
    recipient: str,
    *,
    kind: str,
    clan_id: str,
    item: dict,
    item_id: str,
    actor: dict,
    text: str | None = None,
) -> None:
    """kind is "cheers", "comments", or "encouragement"."""
    if recipient == actor["id"]:
        return
    at = days.now()
    key = item_id if kind == "encouragement" else f"{item_id}_{kind}"
    ref = store.notifications(recipient).document(key)
    previous = ref.get()
    pushed_at = (previous.to_dict() or {}).get("pushed_at") if previous.exists else None
    should_push = kind == "encouragement" or pushed_at is None or at - pushed_at > PUSH_GAP

    data = {
        "type": kind,
        "clan_id": clan_id,
        "item_id": item_id,
        "item_type": item.get("type"),
        "actor_ids": firestore.ArrayUnion([actor["id"]]),
        "last_actor_id": actor["id"],
        "text": text,
        "updated_at": at,
        "read": False,
        "expires_at": item["expires_at"],
    }
    if should_push:
        data["pushed_at"] = at
    ref.set(data, merge=True)
    store.bump_user(recipient)

    if not should_push:
        return
    name = actor["name"]
    what = "your day" if item.get("type") == "day" else "your post"
    if kind == "cheers":
        title, body = "CRUSH", f"{name} cheered {what}."
    elif kind == "comments":
        title, body = f"{name} commented", (text or "")[:120]
    else:
        title, body = f"{name} encouraged you", (text or "")[:120]
    tasks.add_task(
        push.send,
        recipient,
        title=title,
        body=body,
        link=_link(clan_id, item_id),
        tag=f"{kind}-{item_id}",
        kind="cheers",
    )


def drop_for_item(uid: str, clan_id: str, item_id: str) -> None:
    """Remove a member's notifications that point at a deleted feed item."""
    query = store.notifications(uid).where(filter=store.where("item_id", "==", item_id))
    for snap in query.stream():
        if snap.get("clan_id") == clan_id:
            snap.reference.delete()
