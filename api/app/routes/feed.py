"""Reactions, comments, and encouragement on the clan feed."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from google.cloud import firestore

from .. import days, store
from ..firebase import db
from ..schemas import CommentIn, EncourageIn, IdPath, ReactionIn
from ..security import Member, get_member
from ..services import clans, notify, ratelimit, views

router = APIRouter(prefix="/api", tags=["feed"])

MAX_COMMENTS = 100
GONE = "That post is gone. Activity clears after yesterday."


def _live_item(clan_id: str, item_id: str) -> tuple[object, dict]:
    ref = store.item_ref(clan_id, item_id)
    snap = ref.get()
    item = snap.to_dict() or {}
    if not snap.exists or item.get("expires_at") is None or item["expires_at"] <= days.now():
        raise HTTPException(status.HTTP_404_NOT_FOUND, GONE)
    return ref, item


def _check_not_blocked(uid: str, item: dict) -> None:
    for other in (item.get("actor_id"), item.get("recipient_id")):
        if other and other != uid and store.is_blocked_between(uid, other):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You can't interact with this member.")


@router.post("/clans/{clan_id}/items/{item_id}/reactions")
def react(
    clan_id: IdPath, item_id: IdPath, body: ReactionIn, tasks: BackgroundTasks, member: Member = Depends(get_member)
) -> dict:
    uid = member.uid
    clans.require_membership(clan_id, uid)
    ratelimit.hit(uid, "react")
    ref, item = _live_item(clan_id, item_id)
    if item.get("actor_id") == uid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Cheer someone else's day.")
    _check_not_blocked(uid, item)
    if body.kind not in views._allowed_reactions(item):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That reaction doesn't fit this post.")
    adding = uid not in ((item.get("reactions") or {}).get(body.kind) or [])
    change = firestore.ArrayUnion([uid]) if adding else firestore.ArrayRemove([uid])
    ref.update({store.path("reactions", body.kind): change})
    store.bump_clan(clan_id)
    if adding:
        notify.notify(
            tasks,
            item["actor_id"],
            kind="cheers",
            clan_id=clan_id,
            item=item,
            item_id=item_id,
            actor=store.person(uid, member.profile),
        )
    return {"kind": body.kind, "active": adding}


@router.post("/clans/{clan_id}/items/{item_id}/comments", status_code=status.HTTP_201_CREATED)
def add_comment(
    clan_id: IdPath, item_id: IdPath, body: CommentIn, tasks: BackgroundTasks, member: Member = Depends(get_member)
) -> dict:
    uid = member.uid
    clans.require_membership(clan_id, uid)
    ratelimit.hit(uid, "comment")
    ref, item = _live_item(clan_id, item_id)
    _check_not_blocked(uid, item)
    if len(item.get("comments") or []) >= MAX_COMMENTS:
        raise HTTPException(status.HTTP_409_CONFLICT, "This post has plenty of love already.")
    comment = {"id": uuid.uuid4().hex[:16], "user_id": uid, "body": body.body, "created_at": days.now()}
    ref.update({"comments": firestore.ArrayUnion([comment])})
    store.bump_clan(clan_id)
    me = store.person(uid, member.profile)
    for recipient in {item.get("actor_id"), item.get("recipient_id")} - {None, uid}:
        notify.notify(
            tasks, recipient, kind="comments", clan_id=clan_id, item=item, item_id=item_id, actor=me, text=body.body
        )
    return {"id": comment["id"]}


@router.delete("/clans/{clan_id}/items/{item_id}/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_comment(clan_id: IdPath, item_id: IdPath, comment_id: IdPath, member: Member = Depends(get_member)) -> Response:
    uid = member.uid
    _, membership = clans.require_membership(clan_id, uid)
    ref = store.item_ref(clan_id, item_id)

    @firestore.transactional
    def txn(tx) -> None:
        snap = ref.get(transaction=tx)
        if not snap.exists:
            return
        comments = (snap.to_dict() or {}).get("comments") or []
        target = next((c for c in comments if c.get("id") == comment_id), None)
        if target is None:
            return
        if target.get("user_id") != uid and membership.get("role") != "owner":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only delete your own comments.")
        tx.update(ref, {"comments": [c for c in comments if c.get("id") != comment_id]})

    txn(db().transaction())
    store.bump_clan(clan_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/clans/{clan_id}/encouragements", status_code=status.HTTP_201_CREATED)
def encourage(clan_id: IdPath, body: EncourageIn, tasks: BackgroundTasks, member: Member = Depends(get_member)) -> dict:
    uid = member.uid
    clans.require_membership(clan_id, uid)
    if body.recipient_id == uid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Encourage someone else in your clan.")
    if not store.member_ref(clan_id, body.recipient_id).get().exists:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "They're not in this clan anymore.")
    if store.is_blocked_between(uid, body.recipient_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can't interact with this member.")
    ratelimit.hit(uid, "encourage")

    at = days.now()
    today = days.today(member.tz, at)
    ref = store.feed(clan_id).document()
    item = {
        "type": "encouragement",
        "actor_id": uid,
        "recipient_id": body.recipient_id,
        "body": body.message,
        "local_date": today.isoformat(),
        "is_comeback": False,
        "created_at": at,
        "last_activity_at": at,
        "day_ends_at": days.day_ends_at(today, member.tz),
        "expires_at": days.expires_at(today, member.tz),
        "reactions": {},
        "comments": [],
    }
    ref.set(item)
    store.bump_clan(clan_id)
    notify.notify(
        tasks,
        body.recipient_id,
        kind="encouragement",
        clan_id=clan_id,
        item=item,
        item_id=ref.id,
        actor=store.person(uid, member.profile),
        text=body.message,
    )
    return {"id": ref.id}
