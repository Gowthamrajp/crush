"""Clan membership, schedules, pulse, and day-card upkeep."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta

from fastapi import HTTPException, status
from google.cloud import firestore

from .. import days, store
from ..firebase import bucket, db
from ..security import Member
from . import notify

log = logging.getLogger("crush.clans")

MAX_MEMBERS = 50
MAX_CLANS_PER_MEMBER = 5


def new_invite_token() -> str:
    return secrets.token_urlsafe(24)  # 192 random bits


def require_membership(clan_id: str, uid: str) -> tuple[dict, dict]:
    clan = store.clan_ref(clan_id).get()
    if not clan.exists:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That clan doesn't exist anymore.")
    membership = store.member_ref(clan_id, uid).get()
    if not membership.exists:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You're not in this clan.")
    return clan.to_dict() or {}, membership.to_dict() or {}


def require_owner(clan_id: str, uid: str) -> dict:
    clan, membership = require_membership(clan_id, uid)
    if membership.get("role") != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the clan owner can do that.")
    return clan


# Schedules and pulse -------------------------------------------------------------------

def schedule_days(clan_id: str, mine: list[tuple[str, dict]], shares: store.Shares) -> list[int]:
    found: set[int] = set()
    for commitment_id, commitment in mine:
        if clan_id in shares.get(commitment_id, {}):
            found.update(commitment.get("days") or [])
    return sorted(found)


def sync_schedule(uid: str, tz: str, clan_ids) -> None:
    """Store which weekdays this member has goals shared with each clan.

    The clan document keeps `schedule.{uid} = {tz, days}`, so the pulse ("18 of 21 showed up
    today") can be computed from one document read.
    """
    mine = store.my_commitments(uid)
    shares = store.my_shares(uid)
    for clan_id in set(clan_ids):
        if not store.member_ref(clan_id, uid).get().exists:
            continue
        store.clan_ref(clan_id).update({store.path("schedule", uid): {"tz": tz, "days": schedule_days(clan_id, mine, shares)}})


def expected_today(schedule: dict | None, at: datetime) -> set[str]:
    expected: set[str] = set()
    for uid, entry in (schedule or {}).items():
        try:
            weekday = days.today(entry.get("tz") or "UTC", at).isoweekday()
        except Exception:  # an unknown zone name should never break the pulse
            continue
        if weekday in (entry.get("days") or []):
            expected.add(uid)
    return expected


def showed_up_today(clan_id: str, at: datetime) -> int:
    query = store.feed(clan_id).where(filter=store.where("type", "==", "day")).where(
        filter=store.where("day_ends_at", ">", at)
    )
    result = query.count(alias="n").get()
    return int(result[0][0].value)


def pulse(clan: dict, showed_up: int, at: datetime) -> dict:
    expected = len(expected_today(clan.get("schedule"), at))
    return {"showed_up": showed_up, "expected": max(expected, showed_up)}


# Day cards ---------------------------------------------------------------------------

def new_day_card(uid: str, local_date, tz: str, at: datetime, is_comeback: bool) -> dict:
    return {
        "type": "day",
        "actor_id": uid,
        "recipient_id": None,
        "body": None,
        "local_date": local_date.isoformat(),
        "is_comeback": is_comeback,
        "created_at": at,
        "last_activity_at": at,
        "day_ends_at": days.day_ends_at(local_date, tz),
        "expires_at": days.expires_at(local_date, tz),
        "reactions": {},
        "comments": [],
    }


def refresh_day_cards(member: Member, clan_ids) -> None:
    """Make a member's day cards match what each clan can see, after goals or sharing change.

    A card with no visible check-ins left is deleted, with its reactions and comments, for
    today and yesterday alike. A clan that newly sees a goal already crushed today gets
    today's card, dated at that check-in. It never gets yesterday's: no backlog.
    """
    uid, tz = member.uid, member.tz
    at = days.now()
    today = days.today(tz, at)
    shares = store.my_shares(uid)
    for clan_id in set(clan_ids):
        if not store.member_ref(clan_id, uid).get().exists:
            continue
        shared = {cid: by_clan[clan_id] for cid, by_clan in shares.items() if clan_id in by_clan}
        for day in (today, today - timedelta(days=1)):
            local = day.isoformat()
            refs = [store.checkin_ref(cid, local) for cid, shared_on in shared.items() if store.visible_on(shared_on, local)]
            seen = [snap.to_dict() or {} for snap in db().get_all(refs) if snap.exists] if refs else []
            card_ref = store.item_ref(clan_id, store.day_card_id(uid, local))
            card = card_ref.get()
            if card.exists and not seen:
                card_ref.delete()
                notify.drop_for_item(uid, clan_id, card_ref.id)
            elif not card.exists and seen and day == today:
                latest = max((c.get("created_at") for c in seen if c.get("created_at")), default=at)
                card_ref.set(new_day_card(uid, day, tz, latest, is_comeback=False))
        store.bump_clan(clan_id)


# Membership ------------------------------------------------------------------------------

def create_clan(member: Member, name: str, description: str, category: str, visibility: str) -> str:
    uid, tz = member.uid, member.tz
    at = days.now()
    clan_ref = store.clans().document()
    user_ref = store.user_ref(uid)

    @firestore.transactional
    def txn(tx) -> None:
        user = user_ref.get(transaction=tx).to_dict() or {}
        if len(user.get("clan_ids") or []) >= MAX_CLANS_PER_MEMBER:
            raise HTTPException(status.HTTP_409_CONFLICT, "You're in 5 clans already. Leave one to start another.")
        tx.set(
            clan_ref,
            {
                "name": name,
                "name_lower": name.lower(),
                "description": description,
                "category": category,
                "visibility": visibility,
                "invite_token": new_invite_token(),
                "owner_id": uid,
                "member_count": 1,
                "schedule": {uid: {"tz": tz, "days": []}},
                "removed_ids": [],
                "cover_url": None,
                "cover_path": None,
                "created_at": at,
            },
        )
        tx.set(store.member_ref(clan_ref.id, uid), {"user_id": uid, "role": "owner", "joined_at": at})
        tx.update(user_ref, {"clan_ids": firestore.ArrayUnion([clan_ref.id])})
        tx.set(store.clan_signal_ref(clan_ref.id), {"version": 1})

    txn(db().transaction())
    return clan_ref.id


def join_clan(member: Member, clan_id: str, token: str | None) -> bool:
    """Join a public clan, or any clan with its invite token. Returns False if already a member."""
    uid, tz = member.uid, member.tz
    at = days.now()
    today = days.today(tz, at)
    clan_ref = store.clan_ref(clan_id)
    member_ref = store.member_ref(clan_id, uid)
    user_ref = store.user_ref(uid)
    notice_ref = store.item_ref(clan_id, store.join_notice_id(uid, today.isoformat()))

    @firestore.transactional
    def txn(tx) -> bool:
        clan_snap = clan_ref.get(transaction=tx)
        if not clan_snap.exists:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "That clan doesn't exist anymore.")
        clan = clan_snap.to_dict() or {}
        if token is not None:
            if not secrets.compare_digest(str(clan.get("invite_token") or ""), token):
                raise HTTPException(status.HTTP_404_NOT_FOUND, "This invite link has been reset. Ask for a new one.")
        elif clan.get("visibility") != "public":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This clan is invite-only.")
        if uid in (clan.get("removed_ids") or []):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You can't rejoin this clan.")
        if member_ref.get(transaction=tx).exists:
            return False
        user = user_ref.get(transaction=tx).to_dict() or {}
        if len(user.get("clan_ids") or []) >= MAX_CLANS_PER_MEMBER:
            raise HTTPException(status.HTTP_409_CONFLICT, "You're in 5 clans already. Leave one to join another.")
        if int(clan.get("member_count") or 0) >= MAX_MEMBERS:
            raise HTTPException(status.HTTP_409_CONFLICT, "This clan is full. Try a similar one, or start your own.")

        tx.set(member_ref, {"user_id": uid, "role": "member", "joined_at": at})
        tx.update(
            clan_ref,
            {"member_count": firestore.Increment(1), store.path("schedule", uid): {"tz": tz, "days": []}},
        )
        tx.update(user_ref, {"clan_ids": firestore.ArrayUnion([clan_id])})
        tx.set(
            notice_ref,
            {
                "type": "joined",
                "actor_id": uid,
                "recipient_id": None,
                "body": None,
                "local_date": today.isoformat(),
                "is_comeback": False,
                "created_at": at,
                "last_activity_at": at,
                "day_ends_at": days.day_ends_at(today, tz),
                "expires_at": days.expires_at(today, tz),
                "reactions": {},
                "comments": [],
            },
        )
        store.bump_clan(clan_id, tx)
        return True

    return txn(db().transaction())


def remove_member(clan_id: str, uid: str, *, by_owner: bool = False) -> None:
    """Take a member out of a clan, with everything they posted there.

    Used for leaving, for an owner removing someone, and for account deletion. The earliest
    remaining member becomes owner if the owner leaves. A clan with no members is deleted.
    """
    clan_ref = store.clan_ref(clan_id)
    member_ref = store.member_ref(clan_id, uid)
    user_ref = store.user_ref(uid)

    @firestore.transactional
    def txn(tx) -> dict:
        clan_snap = clan_ref.get(transaction=tx)
        member_snap = member_ref.get(transaction=tx)
        user_snap = user_ref.get(transaction=tx)
        if not clan_snap.exists or not member_snap.exists:
            return {"changed": False}
        clan = clan_snap.to_dict() or {}
        earliest = store.members(clan_id).order_by("joined_at").limit(3).stream(transaction=tx)
        others = [snap for snap in earliest if snap.id != uid]

        tx.delete(member_ref)
        if user_snap.exists:
            tx.update(user_ref, {"clan_ids": firestore.ArrayRemove([clan_id])})
        if not others:
            tx.delete(clan_ref)
            return {"changed": True, "clan_deleted": True, "cover_path": clan.get("cover_path")}

        updates = {"member_count": firestore.Increment(-1), store.path("schedule", uid): firestore.DELETE_FIELD}
        if by_owner:
            updates["removed_ids"] = firestore.ArrayUnion([uid])
        if (member_snap.to_dict() or {}).get("role") == "owner":
            tx.update(others[0].reference, {"role": "owner"})
            updates["owner_id"] = others[0].id
        tx.update(clan_ref, updates)
        return {"changed": True, "clan_deleted": False}

    result = txn(db().transaction())
    if not result["changed"]:
        return

    # Leaving ends every goal's visibility in this clan. Rejoining starts with nothing shared.
    store.delete_query(store.shares().where(filter=store.where("user_id", "==", uid)).where(filter=store.where("clan_id", "==", clan_id)))
    for snap in store.notifications(uid).where(filter=store.where("clan_id", "==", clan_id)).stream():
        snap.reference.delete()

    if result["clan_deleted"]:
        _delete_clan_contents(clan_id, result.get("cover_path"))
        return

    store.delete_query(store.feed(clan_id).where(filter=store.where("actor_id", "==", uid)))
    store.delete_query(store.feed(clan_id).where(filter=store.where("recipient_id", "==", uid)))
    _scrub_reactions_and_comments(clan_id, uid)
    store.bump_clan(clan_id)


def _scrub_reactions_and_comments(clan_id: str, uid: str) -> None:
    for snap in store.feed(clan_id).stream():
        item = snap.to_dict() or {}
        updates = {}
        for kind, ids in (item.get("reactions") or {}).items():
            if uid in (ids or []):
                updates[store.path("reactions", kind)] = firestore.ArrayRemove([uid])
        comments = item.get("comments") or []
        kept = [c for c in comments if c.get("user_id") != uid]
        if len(kept) != len(comments):
            updates["comments"] = kept
        if updates:
            snap.reference.update(updates)


def _delete_clan_contents(clan_id: str, cover_path: str | None) -> None:
    store.delete_query(store.feed(clan_id))
    store.delete_query(store.members(clan_id))
    store.delete_query(store.shares().where(filter=store.where("clan_id", "==", clan_id)))
    store.clan_signal_ref(clan_id).delete()
    delete_cover(cover_path)


def delete_cover(cover_path: str | None) -> None:
    if not cover_path:
        return
    try:
        bucket().blob(cover_path).delete()
    except Exception:  # a missing photo shouldn't block leaving or deleting a clan
        log.warning("could not delete a clan cover")
