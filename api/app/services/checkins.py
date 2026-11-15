"""Check-ins: crush a goal for today, edit its note, or undo it.

The server decides the member's local date. Nobody can check in for yesterday.
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import HTTPException, status
from google.cloud import firestore

from .. import days, store
from ..firebase import db
from ..security import Member
from . import clans, notify


def _owned_commitment(snap, uid: str) -> dict:
    if not snap.exists or (snap.to_dict() or {}).get("user_id") != uid:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That goal doesn't exist.")
    return snap.to_dict() or {}


def _is_comeback(
    membership: dict, mine: list[tuple[str, dict]], shares: store.Shares, clan_id: str, today, tz: str, crushed_yesterday: bool
) -> bool:
    """A first check-in today counts as a comeback when the member could have checked in
    yesterday where this clan could see it, and didn't. CRUSH can't know how long they were away."""
    if crushed_yesterday:
        return False
    yesterday = today - timedelta(days=1)
    joined_at = membership.get("joined_at")
    if joined_at is None or joined_at >= days.start_of(yesterday, tz):
        return False
    today_start = days.start_of(today, tz)
    for commitment_id, commitment in mine:
        created_at = commitment.get("created_at")
        if (
            store.visible_on(shares.get(commitment_id, {}).get(clan_id), yesterday.isoformat())
            and created_at is not None
            and created_at < today_start
            and yesterday.isoweekday() in (commitment.get("days") or [])
        ):
            return True
    return False


def check_in(member: Member, commitment_id: str, note: str) -> None:
    uid, tz = member.uid, member.tz
    at = days.now()
    local = days.local_now(tz, at)
    today = local.date()
    yesterday = today - timedelta(days=1)
    commitment_ref = store.commitments().document(commitment_id)
    checkin_ref = store.checkin_ref(commitment_id, today.isoformat())

    @firestore.transactional
    def txn(tx) -> None:
        commitment = _owned_commitment(commitment_ref.get(transaction=tx), uid)
        if today.isoweekday() not in (commitment.get("days") or []):
            raise HTTPException(status.HTTP_409_CONFLICT, "This goal rests today.")
        until = commitment.get("until")
        if commitment.get("kind") == "break" and until and local.time() < days.parse_hhmm(until):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Hold the line until {until}, then crush it.")
        if checkin_ref.get(transaction=tx).exists:
            return

        shares = store.my_shares(uid, transaction=tx)
        clan_ids = [cid for cid, shared_on in shares.get(commitment_id, {}).items() if store.visible_on(shared_on, today.isoformat())]
        member_snaps = db().get_all([store.member_ref(cid, uid) for cid in clan_ids], transaction=tx) if clan_ids else []
        memberships = {snap.reference.parent.parent.id: snap.to_dict() or {} for snap in member_snaps if snap.exists}
        card_refs = {cid: store.item_ref(cid, store.day_card_id(uid, today.isoformat())) for cid in memberships}
        prev_refs = {cid: store.item_ref(cid, store.day_card_id(uid, yesterday.isoformat())) for cid in memberships}
        refs = list(card_refs.values()) + list(prev_refs.values())
        existing = {snap.reference.path for snap in db().get_all(refs, transaction=tx) if snap.exists} if refs else set()
        mine = [
            (snap.id, snap.to_dict() or {})
            for snap in store.commitments().where(filter=store.where("user_id", "==", uid)).stream(transaction=tx)
        ]

        tx.create(
            checkin_ref,
            {
                "user_id": uid,
                "commitment_id": commitment_id,
                "local_date": today.isoformat(),
                "note": note or None,
                "created_at": at,
                "expires_at": days.expires_at(today, tz),
            },
        )
        for clan_id, card_ref in card_refs.items():
            if card_ref.path in existing:
                tx.update(card_ref, {"last_activity_at": at})
            else:
                comeback = _is_comeback(
                    memberships[clan_id], mine, shares, clan_id, today, tz, crushed_yesterday=prev_refs[clan_id].path in existing
                )
                tx.set(card_ref, clans.new_day_card(uid, today, tz, at, comeback))
            store.bump_clan(clan_id, tx)

    txn(db().transaction())


def edit_note(member: Member, commitment_id: str, note: str) -> None:
    uid = member.uid
    today = days.today(member.tz)
    _owned_commitment(store.commitments().document(commitment_id).get(), uid)
    ref = store.checkin_ref(commitment_id, today.isoformat())
    if not ref.get().exists:
        raise HTTPException(status.HTTP_409_CONFLICT, "Crush it first, then add a note.")
    ref.update({"note": note or None})
    for clan_id in store.my_shares(uid).get(commitment_id, {}):
        store.bump_clan(clan_id)


def undo(member: Member, commitment_id: str) -> None:
    uid, tz = member.uid, member.tz
    today = days.today(tz).isoformat()
    commitment_ref = store.commitments().document(commitment_id)
    checkin_ref = store.checkin_ref(commitment_id, today)

    @firestore.transactional
    def txn(tx) -> list[tuple[str, str]]:
        _owned_commitment(commitment_ref.get(transaction=tx), uid)
        if not checkin_ref.get(transaction=tx).exists:
            return []
        shares = store.my_shares(uid, transaction=tx)
        others = [cid for cid in shares if cid != commitment_id]
        other_refs = [store.checkin_ref(cid, today) for cid in others]
        crushed = {snap.reference.id for snap in db().get_all(other_refs, transaction=tx) if snap.exists} if other_refs else set()

        removed: list[tuple[str, str]] = []
        tx.delete(checkin_ref)
        for clan_id in shares.get(commitment_id, {}):
            still_crushed = any(
                store.visible_on(by_clan.get(clan_id), today) and f"{cid}_{today}" in crushed
                for cid, by_clan in shares.items()
                if cid != commitment_id
            )
            if not still_crushed:
                card_id = store.day_card_id(uid, today)
                tx.delete(store.item_ref(clan_id, card_id))
                removed.append((clan_id, card_id))
            store.bump_clan(clan_id, tx)
        return removed

    for clan_id, card_id in txn(db().transaction()):
        notify.drop_for_item(uid, clan_id, card_id)
