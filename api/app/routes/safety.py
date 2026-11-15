"""Blocking and reporting."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response, status

from .. import days, store
from ..schemas import BlockIn, IdPath, ReportIn
from ..security import Member, get_member
from ..services import clans, ratelimit

router = APIRouter(prefix="/api", tags=["safety"])

REPORT_RETENTION = timedelta(days=30)


@router.get("/blocks")
def list_blocks(member: Member = Depends(get_member)) -> list[dict]:
    ids = [snap.get("blocked_id") for snap in store.blocks().where(filter=store.where("blocker_id", "==", member.uid)).stream()]
    profiles = store.get_profiles(ids)
    return [store.person(uid, profiles.get(uid)) for uid in ids]


@router.post("/blocks", status_code=status.HTTP_204_NO_CONTENT)
def block(body: BlockIn, member: Member = Depends(get_member)) -> Response:
    if body.user_id == member.uid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You can't block yourself.")
    store.blocks().document(f"{member.uid}_{body.user_id}").set(
        {"blocker_id": member.uid, "blocked_id": body.user_id, "created_at": days.now()}
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/blocks/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def unblock(user_id: IdPath, member: Member = Depends(get_member)) -> Response:
    store.blocks().document(f"{member.uid}_{user_id}").delete()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _content_copy(clan_id: str, body: ReportIn) -> str:
    """A copy of what was reported, so moderators can act after the original expires. It holds
    only what the clan could see: the goals shared with it, and their check-ins."""
    profile = store.user_ref(body.user_id).get().to_dict() or {}
    lines = [f"Member: {profile.get('display_name') or 'unknown'}"]
    shared_on = {cid: by_clan[clan_id] for cid, by_clan in store.my_shares(body.user_id).items() if clan_id in by_clan}
    shared = [(cid, c) for cid, c in store.my_commitments(body.user_id) if cid in shared_on]
    if body.item_id:
        item = store.item_ref(clan_id, body.item_id).get().to_dict() or {}
        if body.comment_id:
            comment = next((c for c in item.get("comments") or [] if c.get("id") == body.comment_id), None)
            lines.append(f"Comment: {(comment or {}).get('body') or '(deleted)'}")
        elif item.get("type") == "encouragement":
            lines.append(f"Encouragement: {item.get('body')}")
        elif item.get("type") == "day":
            local = item.get("local_date", "")
            for commitment_id, commitment in shared:
                if not store.visible_on(shared_on.get(commitment_id), local):
                    continue
                checkin = store.checkin_ref(commitment_id, local).get().to_dict()
                if checkin:
                    lines.append(f"Check-in: {commitment.get('title')} | note: {checkin.get('note') or ''}")
    else:
        for _, commitment in shared:
            lines.append(f"Goal: {commitment.get('title')} | why: {commitment.get('why') or ''}")
    return "\n".join(lines)[:4000]


@router.post("/reports", status_code=status.HTTP_201_CREATED)
def report(body: ReportIn, member: Member = Depends(get_member)) -> dict:
    clans.require_membership(body.clan_id, member.uid)
    if body.user_id == member.uid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You can't report yourself.")
    ratelimit.hit(member.uid, "report")
    at = days.now()
    store.reports().document().set(
        {
            "reporter_id": member.uid,
            "reported_user_id": body.user_id,
            "clan_id": body.clan_id,
            "item_id": body.item_id,
            "comment_id": body.comment_id,
            "reason": body.reason,
            "content_copy": _content_copy(body.clan_id, body),
            "status": "open",
            "created_at": at,
            "expires_at": at + REPORT_RETENTION,
        }
    )
    return {"ok": True}
