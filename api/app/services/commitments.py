"""Commitments: what a member builds or breaks, on which days, and which clans see it."""

from __future__ import annotations

from fastapi import HTTPException, status

from .. import days, store
from ..schemas import CommitmentIn
from ..security import Member
from . import clans

MAX_COMMITMENTS = 5


def _fields(body: CommitmentIn) -> dict:
    return {
        "title": body.title,
        "kind": body.kind,
        "days": body.days,
        "why": body.why,
        "until": body.until,
        "clan_ids": body.clan_ids,
    }


def _check_clans(member: Member, clan_ids: list[str]) -> None:
    unknown = set(clan_ids) - set(member.clan_ids)
    if unknown:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You can only share with clans you're in.")


def create(member: Member, body: CommitmentIn) -> str:
    _check_clans(member, body.clan_ids)
    mine = store.my_commitments(member.uid)
    if len(mine) >= MAX_COMMITMENTS:
        raise HTTPException(status.HTTP_409_CONFLICT, "Five commitments is the limit. Fewer, crushed, beats more, skipped.")
    ref = store.commitments().document()
    ref.set({**_fields(body), "user_id": member.uid, "created_at": days.now()})
    if body.clan_ids:
        clans.sync_schedule(member.uid, member.tz, body.clan_ids)
        for clan_id in body.clan_ids:
            store.bump_clan(clan_id)
    return ref.id


def _owned(member: Member, commitment_id: str):
    ref = store.commitments().document(commitment_id)
    snap = ref.get()
    if not snap.exists or (snap.to_dict() or {}).get("user_id") != member.uid:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That commitment doesn't exist.")
    return ref, snap.to_dict() or {}


def update(member: Member, commitment_id: str, body: CommitmentIn) -> None:
    _check_clans(member, body.clan_ids)
    ref, old = _owned(member, commitment_id)
    ref.update(_fields(body))
    affected = set(old.get("clan_ids") or []) | set(body.clan_ids)
    if affected:
        clans.sync_schedule(member.uid, member.tz, affected)
        clans.refresh_day_cards(member, affected)


def delete(member: Member, commitment_id: str) -> None:
    ref, old = _owned(member, commitment_id)
    ref.delete()
    store.delete_query(store.checkins().where(filter=store.where("commitment_id", "==", commitment_id)))
    affected = set(old.get("clan_ids") or [])
    if affected:
        clans.sync_schedule(member.uid, member.tz, affected)
        clans.refresh_day_cards(member, affected)
