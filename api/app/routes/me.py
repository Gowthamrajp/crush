"""Profile, settings, push tokens, and account deletion."""

from __future__ import annotations

import hashlib

from fastapi import APIRouter, Depends, Response, status
from google.api_core import exceptions as google_exceptions

from .. import days, store
from ..schemas import ProfileIn, ProfilePatch, PushTokenIn
from ..security import Caller, Member, get_caller, get_member
from ..services import account, push, views

router = APIRouter(prefix="/api", tags=["me"])

AVATAR_COLORS = ["#ff5a1f", "#00a572", "#cc8200", "#5b7cfa", "#b05fd8", "#e2557b", "#1f9fb4"]


def _avatar_color(uid: str) -> str:
    return AVATAR_COLORS[int(hashlib.sha256(uid.encode()).hexdigest(), 16) % len(AVATAR_COLORS)]


def _google(caller: Caller) -> dict:
    return {"name": caller.name, "picture": caller.picture}


@router.get("/me")
def read_me(caller: Caller = Depends(get_caller)) -> dict:
    ref = store.user_ref(caller.uid)
    snap = ref.get()
    if not snap.exists:
        return {"profile": None, "google": _google(caller)}
    profile = snap.to_dict() or {}
    if profile.get("use_google_photo") and caller.picture and profile.get("photo_url") != caller.picture:
        ref.update({"photo_url": caller.picture})
        profile["photo_url"] = caller.picture
    return {"profile": views.profile_out(caller.uid, profile), "google": _google(caller)}


@router.post("/me", status_code=status.HTTP_201_CREATED)
def create_me(body: ProfileIn, caller: Caller = Depends(get_caller)) -> dict:
    ref = store.user_ref(caller.uid)
    profile = {
        "display_name": body.display_name,
        "timezone": body.timezone,
        "use_google_photo": body.use_google_photo,
        "photo_url": caller.picture if body.use_google_photo else None,
        "avatar_color": _avatar_color(caller.uid),
        "reminder_enabled": False,
        "reminder_time": "20:00",
        "cheers_push": True,
        "clan_ids": [],
        "created_at": days.now(),
    }
    try:
        ref.create(profile)
    except google_exceptions.AlreadyExists:
        profile = ref.get().to_dict() or {}
    return {"profile": views.profile_out(caller.uid, profile), "google": _google(caller)}


@router.patch("/me")
def update_me(body: ProfilePatch, member: Member = Depends(get_member)) -> dict:
    updates = body.model_dump(exclude_none=True)
    if "use_google_photo" in updates:
        updates["photo_url"] = member.caller.picture if updates["use_google_photo"] else None
    if updates:
        store.user_ref(member.uid).update(updates)
    if body.timezone and body.timezone != member.tz:
        for clan_id in member.clan_ids:
            if store.member_ref(clan_id, member.uid).get().exists:
                store.clan_ref(clan_id).update({store.path("schedule", member.uid, "tz"): body.timezone})
    return {"profile": views.profile_out(member.uid, {**member.profile, **updates})}


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(caller: Caller = Depends(get_caller)) -> Response:
    account.delete_account(caller.uid)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/me/push-tokens", status_code=status.HTTP_204_NO_CONTENT)
def add_push_token(body: PushTokenIn, member: Member = Depends(get_member)) -> Response:
    store.push_tokens(member.uid).document(push.token_id(body.token)).set({"token": body.token, "created_at": days.now()})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/me/push-tokens/remove", status_code=status.HTTP_204_NO_CONTENT)
def remove_push_token(body: PushTokenIn, member: Member = Depends(get_member)) -> Response:
    store.push_tokens(member.uid).document(push.token_id(body.token)).delete()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
