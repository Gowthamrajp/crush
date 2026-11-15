"""Goal sharing: which clans see which goals.

Goals belong to members, and so does their visibility. A clan sees only the goals each member
chose to share with it. Each share is its own document, commitment_shares/{goal}_{clan}, so a
goal can be shared with several clans without being copied, and sharing changes never touch
the goal itself.

`shared_on` is the member's local date when sharing began. A clan sees the goal's check-ins
from that day on, never a backlog from before. Changes apply at once, to today and yesterday.
"""

from __future__ import annotations

from fastapi import HTTPException, status
from google.cloud import firestore

from .. import days, store
from ..firebase import db
from ..security import Member
from . import clans


def check_clans(member: Member, clan_ids) -> None:
    if set(clan_ids) - set(member.clan_ids):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You can only share with clans you're in.")


def _apply(member: Member, adds: set[tuple[str, str]], removes: set[tuple[str, str]]) -> None:
    if not adds and not removes:
        return
    today = days.today(member.tz).isoformat()
    batch = db().batch()
    for commitment_id, clan_id in removes:
        batch.delete(store.share_ref(commitment_id, clan_id))
    for commitment_id, clan_id in adds:
        batch.set(
            store.share_ref(commitment_id, clan_id),
            {"user_id": member.uid, "commitment_id": commitment_id, "clan_id": clan_id, "shared_on": today},
        )
    for commitment_id in {cid for cid, _ in adds | removes}:
        # Goals made before sharing had its own documents kept a clan list. Drop it once the
        # goal's sharing changes, so it can't drift from the share documents.
        batch.update(store.commitments().document(commitment_id), {"clan_ids": firestore.DELETE_FIELD})
    batch.commit()


def set_goal_clans(member: Member, commitment_id: str, clan_ids: list[str], current: dict[str, str]) -> set[str]:
    """Share one goal with exactly these clans. Returns the clans whose view changed."""
    check_clans(member, clan_ids)
    wanted, had = set(clan_ids), set(current)
    _apply(member, {(commitment_id, c) for c in wanted - had}, {(commitment_id, c) for c in had - wanted})
    return wanted ^ had


def set_clan_goals(member: Member, clan_id: str, commitment_ids: list[str]) -> None:
    """Choose exactly which of the member's goals one clan sees, when joining or later."""
    clans.require_membership(clan_id, member.uid)
    mine = {cid for cid, _ in store.my_commitments(member.uid)}
    if set(commitment_ids) - mine:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You can only share your own goals.")
    shares = store.my_shares(member.uid)
    wanted = set(commitment_ids)
    had = {cid for cid, by_clan in shares.items() if clan_id in by_clan}
    if wanted == had:
        return
    _apply(member, {(cid, clan_id) for cid in wanted - had}, {(cid, clan_id) for cid in had - wanted})
    clans.sync_schedule(member.uid, member.tz, [clan_id])
    clans.refresh_day_cards(member, [clan_id])
