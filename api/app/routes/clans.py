"""Clans: create, view, edit, invite, join, leave, remove members, and discover."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status

from .. import store
from ..schemas import Category, ClanIn, ClanSharesIn, IdPath, TokenIn
from ..security import Member, get_member
from ..services import clans, covers, ratelimit, sharing, views

router = APIRouter(prefix="/api", tags=["clans"])


@router.get("/clans")
def list_clans(member: Member = Depends(get_member)) -> list[dict]:
    return views.my_clans(member)


@router.post("/clans", status_code=status.HTTP_201_CREATED)
def create_clan(body: ClanIn, member: Member = Depends(get_member)) -> dict:
    ratelimit.hit(member.uid, "clan_create")
    clan_id = clans.create_clan(member, body.name, body.description, body.category, body.visibility)
    return {"id": clan_id}


@router.get("/clans/{clan_id}")
def read_clan(clan_id: IdPath, member: Member = Depends(get_member)) -> dict:
    return views.clan_view(member, clan_id)


@router.patch("/clans/{clan_id}")
def update_clan(clan_id: IdPath, body: ClanIn, member: Member = Depends(get_member)) -> dict:
    clans.require_owner(clan_id, member.uid)
    store.clan_ref(clan_id).update(
        {
            "name": body.name,
            "name_lower": body.name.lower(),
            "description": body.description,
            "category": body.category,
            "visibility": body.visibility,
        }
    )
    store.bump_clan(clan_id)
    return views.clan_view(member, clan_id)


@router.post("/clans/{clan_id}/cover")
def upload_cover(clan_id: IdPath, file: UploadFile = File(...), member: Member = Depends(get_member)) -> dict:
    clan = clans.require_owner(clan_id, member.uid)
    ratelimit.hit(member.uid, "cover")
    jpeg = covers.process(file.file.read(covers.MAX_BYTES + 1))
    cover_path, cover_url = covers.upload(clan_id, jpeg)
    store.clan_ref(clan_id).update({"cover_path": cover_path, "cover_url": cover_url})
    clans.delete_cover(clan.get("cover_path"))
    store.bump_clan(clan_id)
    return views.clan_view(member, clan_id)


@router.delete("/clans/{clan_id}/cover")
def remove_cover(clan_id: IdPath, member: Member = Depends(get_member)) -> dict:
    clan = clans.require_owner(clan_id, member.uid)
    store.clan_ref(clan_id).update({"cover_path": None, "cover_url": None})
    clans.delete_cover(clan.get("cover_path"))
    store.bump_clan(clan_id)
    return views.clan_view(member, clan_id)


@router.post("/clans/{clan_id}/invite/reset")
def reset_invite(clan_id: IdPath, member: Member = Depends(get_member)) -> dict:
    clans.require_owner(clan_id, member.uid)
    token = clans.new_invite_token()
    store.clan_ref(clan_id).update({"invite_token": token})
    return {"invite_token": token}


@router.post("/invites/preview")
def preview_invite(body: TokenIn, member: Member = Depends(get_member)) -> dict:
    return views.invite_preview(member, body.token)


@router.post("/invites/accept")
def accept_invite(body: TokenIn, member: Member = Depends(get_member)) -> dict:
    ratelimit.hit(member.uid, "join")
    clan = views.find_by_token(body.token)
    clans.join_clan(member, clan.id, body.token)
    return {"id": clan.id}


@router.post("/clans/{clan_id}/join")
def join_public(clan_id: IdPath, member: Member = Depends(get_member)) -> dict:
    ratelimit.hit(member.uid, "join")
    clans.join_clan(member, clan_id, None)
    return {"id": clan_id}


@router.put("/clans/{clan_id}/shares")
def set_shares(clan_id: IdPath, body: ClanSharesIn, member: Member = Depends(get_member)) -> dict:
    """Choose which of your goals this clan sees: right after joining, or any time later."""
    sharing.set_clan_goals(member, clan_id, body.commitment_ids)
    return views.clan_view(member, clan_id)


@router.post("/clans/{clan_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
def leave(clan_id: IdPath, member: Member = Depends(get_member)) -> Response:
    clans.require_membership(clan_id, member.uid)
    clans.remove_member(clan_id, member.uid)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/clans/{clan_id}/members/{user_id}")
def remove_member(clan_id: IdPath, user_id: IdPath, member: Member = Depends(get_member)) -> dict:
    clans.require_owner(clan_id, member.uid)
    if user_id == member.uid:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Use Leave clan to leave your own clan.")
    if not store.member_ref(clan_id, user_id).get().exists:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "They're not in this clan.")
    clans.remove_member(clan_id, user_id, by_owner=True)
    return views.clan_view(member, clan_id)


@router.get("/discover")
def discover(
    q: str = Query("", max_length=60),
    category: Category | None = None,
    member: Member = Depends(get_member),
) -> list[dict]:
    return views.discover(member, q, category)
