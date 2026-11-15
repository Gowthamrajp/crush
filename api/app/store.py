"""Firestore paths and small helpers shared by routes, services, and jobs.

Collections
  users/{uid}                       profile, settings, clan_ids
    notifications/{id}              short-lived, expires with its feed item
    push_tokens/{sha256(token)}
  user_signals/{uid}                {version} the client listens to for new notifications
  clans/{clan_id}                   name, schedule map, invite token, member_count
    members/{uid}
    feed/{item_id}                  short-lived: day cards, encouragements, join notices
  clan_signals/{clan_id}            {version} the client listens to for live updates
  commitments/{id}                  goals (the app calls them goals; the data keeps the old name)
  commitment_shares/{commitment_id}_{clan_id}   which clans see which goals, and from which day
  checkins/{commitment_id}_{local_date}   short-lived
  blocks/{blocker}_{blocked}
  reports/{id}                      kept until resolved, 30 days at most
  rate_limits/{uid}_{action}_{bucket}     one hour
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator
from typing import Any

from google.cloud import firestore
from google.cloud.firestore import FieldFilter
from google.cloud.firestore_v1.field_path import FieldPath

from .firebase import db

FALLBACK_COLOR = "#2d3449"


def where(field: str, op: str, value: Any) -> FieldFilter:
    return FieldFilter(field, op, value)


def path(*parts: str) -> str:
    """A field path that is safe for any map key, such as `schedule.<uid>`."""
    return FieldPath(*parts).to_api_repr()


def users():
    return db().collection("users")


def user_ref(uid: str):
    return users().document(uid)


def clans():
    return db().collection("clans")


def clan_ref(clan_id: str):
    return clans().document(clan_id)


def members(clan_id: str):
    return clan_ref(clan_id).collection("members")


def member_ref(clan_id: str, uid: str):
    return members(clan_id).document(uid)


def feed(clan_id: str):
    return clan_ref(clan_id).collection("feed")


def item_ref(clan_id: str, item_id: str):
    return feed(clan_id).document(item_id)


def commitments():
    return db().collection("commitments")


def shares():
    return db().collection("commitment_shares")


def share_ref(commitment_id: str, clan_id: str):
    return shares().document(f"{commitment_id}_{clan_id}")


Shares = dict[str, dict[str, str]]
"""Which clans see each goal: {commitment_id: {clan_id: shared_on}}."""


def my_shares(uid: str, transaction=None) -> Shares:
    out: Shares = {}
    for snap in shares().where(filter=where("user_id", "==", uid)).stream(transaction=transaction):
        share = snap.to_dict() or {}
        out.setdefault(share.get("commitment_id", ""), {})[share.get("clan_id", "")] = share.get("shared_on") or ""
    return out


def clan_shares(clan_id: str) -> list[dict]:
    return [snap.to_dict() or {} for snap in shares().where(filter=where("clan_id", "==", clan_id)).stream()]


def visible_on(shared_on: str | None, local_date: str) -> bool:
    """A clan sees a goal's check-in only from the day the goal was shared with it, so
    sharing never publishes a backlog. Dates are ISO strings, which compare in order."""
    return bool(shared_on) and shared_on <= local_date


def checkins():
    return db().collection("checkins")


def checkin_ref(commitment_id: str, local_date: str):
    return checkins().document(f"{commitment_id}_{local_date}")


def _opaque(kind: str, uid: str, local_date: str) -> str:
    # Feed item IDs appear in request URLs and logs, so they must not spell out who was
    # active on which day.
    return f"{kind}_{hashlib.sha256(f'{kind}:{uid}:{local_date}'.encode()).hexdigest()[:32]}"


def day_card_id(uid: str, local_date: str) -> str:
    return _opaque("day", uid, local_date)


def join_notice_id(uid: str, local_date: str) -> str:
    return _opaque("joined", uid, local_date)


def notifications(uid: str):
    return user_ref(uid).collection("notifications")


def push_tokens(uid: str):
    return user_ref(uid).collection("push_tokens")


def blocks():
    return db().collection("blocks")


def reports():
    return db().collection("reports")


def rate_limits():
    return db().collection("rate_limits")


def clan_signal_ref(clan_id: str):
    return db().collection("clan_signals").document(clan_id)


def user_signal_ref(uid: str):
    return db().collection("user_signals").document(uid)


def bump_clan(clan_id: str, writer=None) -> None:
    """Tell clients watching this clan to refetch. `writer` can be a batch or transaction."""
    ref = clan_signal_ref(clan_id)
    data = {"version": firestore.Increment(1)}
    if writer is None:
        ref.set(data, merge=True)
    else:
        writer.set(ref, data, merge=True)


def bump_user(uid: str) -> None:
    user_signal_ref(uid).set({"version": firestore.Increment(1)}, merge=True)


def my_commitments(uid: str) -> list[tuple[str, dict]]:
    return [(snap.id, snap.to_dict() or {}) for snap in commitments().where(filter=where("user_id", "==", uid)).stream()]


def get_profiles(uids: Iterable[str]) -> dict[str, dict]:
    ids = sorted({uid for uid in uids if uid})
    if not ids:
        return {}
    snaps = db().get_all([user_ref(uid) for uid in ids])
    return {snap.id: snap.to_dict() or {} for snap in snaps if snap.exists}


def person(uid: str, profile: dict | None) -> dict:
    if not profile:
        return {"id": uid, "name": "Former member", "photo_url": None, "color": FALLBACK_COLOR}
    return {
        "id": uid,
        "name": profile.get("display_name") or "Member",
        "photo_url": profile.get("photo_url"),
        "color": profile.get("avatar_color") or FALLBACK_COLOR,
    }


def hidden_users(uid: str) -> set[str]:
    """Everyone this member blocked, and everyone who blocked them."""
    hidden: set[str] = set()
    for snap in blocks().where(filter=where("blocker_id", "==", uid)).stream():
        hidden.add(snap.get("blocked_id"))
    for snap in blocks().where(filter=where("blocked_id", "==", uid)).stream():
        hidden.add(snap.get("blocker_id"))
    return hidden


def is_blocked_between(a: str, b: str) -> bool:
    refs = [blocks().document(f"{a}_{b}"), blocks().document(f"{b}_{a}")]
    return any(snap.exists for snap in db().get_all(refs))


def chunked(items: list[str], size: int) -> Iterator[list[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def delete_query(query, batch_size: int = 300) -> int:
    """Delete every document a query matches, in batches. Returns the number deleted."""
    deleted = 0
    while True:
        snaps = list(query.limit(batch_size).stream())
        if not snaps:
            return deleted
        batch = db().batch()
        for snap in snaps:
            batch.delete(snap.reference)
        batch.commit()
        deleted += len(snaps)
        if len(snaps) < batch_size:
            return deleted
