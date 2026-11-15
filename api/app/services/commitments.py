"""Goals: what a member builds or breaks, and on which days. Sharing lives in sharing.py.

The app calls them goals. The data and the API keep the older name, commitments.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from google.cloud import firestore

from .. import days, store
from ..schemas import CommitmentIn
from ..security import Member
from . import clans, sharing

# Not a product limit. It only stops one account from filling the database.
MAX_GOALS = 100


def _fields(body: CommitmentIn) -> dict:
    return {"title": body.title, "kind": body.kind, "days": body.days, "why": body.why, "until": body.until}


def create(member: Member, body: CommitmentIn) -> str:
    sharing.check_clans(member, body.clan_ids)
    if len(store.my_commitments(member.uid)) >= MAX_GOALS:
        raise HTTPException(status.HTTP_409_CONFLICT, f"That's {MAX_GOALS} goals. Remove one to add another.")
    ref = store.commitments().document()
    ref.set({**_fields(body), "user_id": member.uid, "created_at": days.now()})
    changed = sharing.set_goal_clans(member, ref.id, body.clan_ids, current={})
    if changed:
        clans.sync_schedule(member.uid, member.tz, changed)
        for clan_id in changed:
            store.bump_clan(clan_id)
    return ref.id


def _owned(member: Member, commitment_id: str):
    ref = store.commitments().document(commitment_id)
    snap = ref.get()
    if not snap.exists or (snap.to_dict() or {}).get("user_id") != member.uid:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That goal doesn't exist.")
    return ref


def update(member: Member, commitment_id: str, body: CommitmentIn) -> None:
    sharing.check_clans(member, body.clan_ids)
    ref = _owned(member, commitment_id)
    current = store.my_shares(member.uid).get(commitment_id, {})
    # The member saw and saved this goal's sharing as it is now, so an old clan list on the
    # goal, from before share documents, no longer applies.
    ref.update({**_fields(body), "clan_ids": firestore.DELETE_FIELD})
    sharing.set_goal_clans(member, commitment_id, body.clan_ids, current)
    # Every clan that saw the goal before or sees it now: days and titles show there too.
    affected = set(current) | set(body.clan_ids)
    if affected:
        clans.sync_schedule(member.uid, member.tz, affected)
        clans.refresh_day_cards(member, affected)


def delete(member: Member, commitment_id: str) -> None:
    ref = _owned(member, commitment_id)
    affected = set(store.my_shares(member.uid).get(commitment_id, {}))
    # Hide it from every clan first. If anything after this fails, the goal is just private.
    store.delete_query(store.shares().where(filter=store.where("commitment_id", "==", commitment_id)))
    ref.delete()
    store.delete_query(store.checkins().where(filter=store.where("commitment_id", "==", commitment_id)))
    if affected:
        clans.sync_schedule(member.uid, member.tz, affected)
        clans.refresh_day_cards(member, affected)
