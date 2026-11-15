"""Account deletion. Immediate and complete, except report copies, which lose the link to the account."""

from __future__ import annotations

from firebase_admin import auth as fb_auth

from .. import store
from ..firebase import app, db
from . import clans


def delete_account(uid: str) -> None:
    profile = store.user_ref(uid).get()
    clan_ids = set((profile.to_dict() or {}).get("clan_ids") or []) if profile.exists else set()
    clan_ids.update(
        snap.reference.parent.parent.id
        for snap in db().collection_group("members").where(filter=store.where("user_id", "==", uid)).stream()
    )
    for clan_id in clan_ids:
        clans.remove_member(clan_id, uid)

    store.delete_query(store.shares().where(filter=store.where("user_id", "==", uid)))
    store.delete_query(store.commitments().where(filter=store.where("user_id", "==", uid)))
    store.delete_query(store.checkins().where(filter=store.where("user_id", "==", uid)))
    store.delete_query(store.notifications(uid))
    store.delete_query(store.push_tokens(uid))
    store.delete_query(store.blocks().where(filter=store.where("blocker_id", "==", uid)))
    store.delete_query(store.blocks().where(filter=store.where("blocked_id", "==", uid)))
    store.delete_query(store.rate_limits().where(filter=store.where("user_id", "==", uid)))
    for field in ("reporter_id", "reported_user_id"):
        for snap in store.reports().where(filter=store.where(field, "==", uid)).stream():
            snap.reference.update({field: None})

    store.user_signal_ref(uid).delete()
    store.user_ref(uid).delete()
    try:
        fb_auth.delete_user(uid, app=app())
    except fb_auth.UserNotFoundError:
        pass
