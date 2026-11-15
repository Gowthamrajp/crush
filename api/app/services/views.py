"""Read models for the app's screens. Nothing older than yesterday is ever returned."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

from fastapi import HTTPException, status

from .. import days, store
from ..firebase import db
from ..security import Member
from . import clans

BASE_REACTIONS = ["appreciate", "inspired", "proud", "keep_going"]


def profile_out(uid: str, profile: dict) -> dict:
    return {
        "id": uid,
        "display_name": profile.get("display_name"),
        "photo_url": profile.get("photo_url"),
        "use_google_photo": bool(profile.get("use_google_photo")),
        "avatar_color": profile.get("avatar_color") or store.FALLBACK_COLOR,
        "timezone": profile.get("timezone") or "UTC",
        "reminder_enabled": bool(profile.get("reminder_enabled")),
        "reminder_time": profile.get("reminder_time") or "20:00",
        "cheers_push": bool(profile.get("cheers_push", True)),
        "clan_ids": list(profile.get("clan_ids") or []),
    }


def clan_summary(clan_id: str, clan: dict, at: datetime, role: str | None = None) -> dict:
    return {
        "id": clan_id,
        "name": clan.get("name"),
        "description": clan.get("description") or "",
        "category": clan.get("category") or "other",
        "visibility": clan.get("visibility") or "private",
        "cover_url": clan.get("cover_url"),
        "member_count": int(clan.get("member_count") or 0),
        "role": role,
        "pulse": clans.pulse(clan, clans.showed_up_today(clan_id, at), at),
    }


def my_clans(member: Member, at: datetime | None = None) -> list[dict]:
    at = at or days.now()
    ids = member.clan_ids
    if not ids:
        return []
    clan_snaps = {snap.id: snap.to_dict() or {} for snap in db().get_all([store.clan_ref(cid) for cid in ids]) if snap.exists}
    role_snaps = db().get_all([store.member_ref(cid, member.uid) for cid in clan_snaps])
    roles = {snap.reference.parent.parent.id: (snap.to_dict() or {}).get("role") for snap in role_snaps if snap.exists}
    return [clan_summary(cid, clan_snaps[cid], at, roles[cid]) for cid in ids if cid in clan_snaps and cid in roles]


def today_view(member: Member) -> dict:
    uid, tz = member.uid, member.tz
    at = days.now()
    today = days.today(tz, at)
    local = today.isoformat()
    mine = sorted(store.my_commitments(uid), key=lambda row: row[1].get("created_at") or at)
    shares = store.my_shares(uid)
    refs = [store.checkin_ref(cid, local) for cid, _ in mine]
    crushed = {snap.id: snap.to_dict() or {} for snap in db().get_all(refs) if snap.exists} if refs else {}

    commitments = []
    for cid, c in mine:
        shared_with = shares.get(cid, {})
        checkin = crushed.get(f"{cid}_{local}")
        until = c.get("until")
        opens_at = days.at_local_time(today, until, tz) if c.get("kind") == "break" and until else None
        commitments.append(
            {
                "id": cid,
                "title": c.get("title"),
                "kind": c.get("kind"),
                "days": c.get("days") or [],
                "why": c.get("why") or "",
                "until": until,
                "clan_ids": [clan_id for clan_id in member.clan_ids if clan_id in shared_with],
                "scheduled_today": today.isoweekday() in (c.get("days") or []),
                "crushed": checkin is not None,
                "note": (checkin or {}).get("note"),
                "crushed_at": days.iso((checkin or {}).get("created_at")),
                "opens_at": days.iso(opens_at),
            }
        )
    return {
        "day": {
            "date": local,
            "weekday": today.isoweekday(),
            "ends_at": days.iso(days.day_ends_at(today, tz)),
            "timezone": tz,
            "now": days.iso(at),
        },
        "commitments": commitments,
        "clans": my_clans(member, at),
    }


def _allowed_reactions(item: dict) -> list[str]:
    if item.get("type") == "joined":
        return ["welcome"]
    if item.get("type") == "day" and item.get("is_comeback"):
        return [*BASE_REACTIONS, "welcome"]
    return list(BASE_REACTIONS)


def clan_view(member: Member, clan_id: str) -> dict:
    uid = member.uid
    at = days.now()
    clan, membership = clans.require_membership(clan_id, uid)
    is_owner = membership.get("role") == "owner"
    hidden = store.hidden_users(uid)

    roster = {snap.id: snap.to_dict() or {} for snap in store.members(clan_id).stream() if snap.id not in hidden}
    items = [
        (snap.id, snap.to_dict() or {})
        for snap in store.feed(clan_id).where(filter=store.where("expires_at", ">", at)).stream()
    ]

    people = set(roster)
    for _, item in items:
        people.update({item.get("actor_id"), item.get("recipient_id")})
        people.update(c.get("user_id") for c in item.get("comments") or [])
    people.discard(None)
    profiles = store.get_profiles(people - hidden)

    # Only the goals each member chose to share with this clan, and only check-ins from the
    # day each was shared, so sharing never reveals a backlog.
    shared_on = {
        share["commitment_id"]: share.get("shared_on")
        for share in store.clan_shares(clan_id)
        if share.get("user_id") in roster and share.get("commitment_id")
    }
    goal_snaps = db().get_all([store.commitments().document(cid) for cid in shared_on]) if shared_on else []
    by_user: dict[str, list[tuple[str, dict]]] = {}
    for snap in goal_snaps:
        commitment = snap.to_dict() or {}
        if snap.exists and commitment.get("user_id") in roster:
            by_user.setdefault(commitment["user_id"], []).append((snap.id, commitment))
    for rows in by_user.values():
        rows.sort(key=lambda row: row[1].get("created_at") or at)

    checkins: dict[str, dict] = {}
    for chunk in store.chunked(sorted(by_user), 30):
        query = store.checkins().where(filter=store.where("user_id", "in", chunk)).where(
            filter=store.where("expires_at", ">", at)
        )
        for snap in query.stream():
            checkin = snap.to_dict() or {}
            goal = checkin.get("commitment_id")
            if goal in shared_on and store.visible_on(shared_on[goal], checkin.get("local_date") or ""):
                checkins[snap.id] = checkin

    live_cards = {
        item.get("actor_id"): item for _, item in items if item.get("type") == "day" and item.get("day_ends_at") > at
    }

    members = []
    for member_uid, membership_doc in roster.items():
        profile = profiles.get(member_uid)
        tz = (profile or {}).get("timezone") or "UTC"
        member_today = days.today(tz, at)
        rows = []
        for cid, commitment in by_user.get(member_uid, []):
            scheduled = member_today.isoweekday() in (commitment.get("days") or [])
            crushed = f"{cid}_{member_today.isoformat()}" in checkins
            rows.append(
                {
                    "id": cid,
                    "title": commitment.get("title"),
                    "kind": commitment.get("kind"),
                    "why": commitment.get("why") or "",
                    "status": "crushed" if crushed else ("not_yet" if scheduled else "rest"),
                }
            )
        joined_at = membership_doc.get("joined_at")
        joined_today = bool(joined_at and joined_at >= days.start_of(member_today, tz))
        card = live_cards.get(member_uid)
        if card and card.get("is_comeback"):
            state = "back_today"
        elif any(row["status"] == "crushed" for row in rows):
            state = "crushed"
        elif joined_today:
            state = "new"
        elif not any(row["status"] == "not_yet" for row in rows):
            state = "rest"
        else:
            state = "not_yet"
        members.append(
            {
                **store.person(member_uid, profile),
                "role": membership_doc.get("role") or "member",
                "is_me": member_uid == uid,
                "joined_today": joined_today,
                "status": state,
                "commitments": rows,
            }
        )
    members.sort(key=lambda row: (not row["is_me"], row["name"].lower()))

    feed: dict[str, list[dict]] = {"today": [], "yesterday": []}
    for item_id, item in items:
        actor_id, recipient_id = item.get("actor_id"), item.get("recipient_id")
        if actor_id in hidden or recipient_id in hidden or actor_id not in roster:
            continue
        entries: list[dict] = []
        all_crushed = False
        if item.get("type") == "day":
            local = item.get("local_date")
            rows = by_user.get(actor_id, [])
            for cid, commitment in rows:
                checkin = checkins.get(f"{cid}_{local}")
                if checkin:
                    entries.append(
                        {
                            "commitment_id": cid,
                            "title": commitment.get("title"),
                            "kind": commitment.get("kind"),
                            "note": checkin.get("note"),
                            "at": days.iso(checkin.get("created_at")),
                        }
                    )
            if not entries:
                continue
            weekday = date.fromisoformat(local).isoweekday()
            due = [
                cid
                for cid, commitment in rows
                if weekday in (commitment.get("days") or [])
                and store.visible_on(shared_on.get(cid), local)
                and (commitment.get("created_at") is None or commitment["created_at"] < item["day_ends_at"])
            ]
            all_crushed = bool(due) and all(f"{cid}_{local}" in checkins for cid in due)

        counts: dict[str, int] = {}
        mine: list[str] = []
        for kind, ids in (item.get("reactions") or {}).items():
            visible = [i for i in ids or [] if i not in hidden]
            if visible:
                counts[kind] = len(visible)
            if uid in (ids or []):
                mine.append(kind)

        comments = [
            {
                "id": c.get("id"),
                "author": store.person(c.get("user_id"), profiles.get(c.get("user_id"))),
                "body": c.get("body"),
                "at": days.iso(c.get("created_at")),
                "can_delete": c.get("user_id") == uid or is_owner,
            }
            for c in item.get("comments") or []
            if c.get("user_id") not in hidden
        ]
        bucket = "today" if item.get("day_ends_at") > at else "yesterday"
        feed[bucket].append(
            {
                "id": item_id,
                "type": item.get("type"),
                "day": bucket,
                "at": days.iso(item.get("last_activity_at")),
                "actor": store.person(actor_id, profiles.get(actor_id)),
                "recipient": store.person(recipient_id, profiles.get(recipient_id)) if recipient_id else None,
                "body": item.get("body"),
                "is_comeback": bool(item.get("is_comeback")),
                "all_crushed": all_crushed,
                "entries": entries,
                "reactions": counts,
                "my_reactions": mine,
                "allowed_reactions": _allowed_reactions(item),
                "comments": comments,
                "mine": actor_id == uid,
            }
        )
    for rows in feed.values():
        rows.sort(key=lambda row: row["at"] or "", reverse=True)

    showed_up = sum(1 for _, item in items if item.get("type") == "day" and item.get("day_ends_at") > at)
    return {
        "clan": {
            "id": clan_id,
            "name": clan.get("name"),
            "description": clan.get("description") or "",
            "category": clan.get("category") or "other",
            "visibility": clan.get("visibility") or "private",
            "cover_url": clan.get("cover_url"),
            "member_count": int(clan.get("member_count") or 0),
            "role": membership.get("role") or "member",
            "owner_id": clan.get("owner_id"),
            "invite_token": clan.get("invite_token"),
        },
        "pulse": clans.pulse(clan, showed_up, at),
        "members": members,
        "feed": feed,
    }


def discover(member: Member, q: str, category: str | None) -> list[dict]:
    at = days.now()
    query = store.clans().where(filter=store.where("visibility", "==", "public"))
    if category:
        query = query.where(filter=store.where("category", "==", category))
    needle = q.strip().lower()
    rows = []
    for snap in query.limit(300).stream():
        clan = snap.to_dict() or {}
        text = f"{clan.get('name_lower') or ''} {(clan.get('description') or '').lower()}"
        if needle and needle not in text:
            continue
        rows.append((snap.id, clan))
    rows.sort(key=lambda row: (-int(row[1].get("member_count") or 0), row[1].get("name_lower") or ""))
    rows = rows[:20]
    hidden = store.hidden_users(member.uid)

    def lookups(row: tuple[str, dict]) -> tuple[int, list[str]]:
        clan_id, _ = row
        showed = clans.showed_up_today(clan_id, at)
        first = [s.id for s in store.members(clan_id).order_by("joined_at").limit(6).stream() if s.id not in hidden]
        return showed, first[:3]

    with ThreadPoolExecutor(max_workers=8) as pool:
        extras = list(pool.map(lookups, rows))
    profiles = store.get_profiles(uid for _, first in extras for uid in first)
    joined = set(member.clan_ids)
    out = []
    for (clan_id, clan), (showed, first) in zip(rows, extras):
        out.append(
            {
                "id": clan_id,
                "name": clan.get("name"),
                "description": clan.get("description") or "",
                "category": clan.get("category") or "other",
                "cover_url": clan.get("cover_url"),
                "member_count": int(clan.get("member_count") or 0),
                "pulse": clans.pulse(clan, showed, at),
                "avatars": [store.person(uid, profiles.get(uid)) for uid in first if uid in profiles],
                "joined": clan_id in joined,
            }
        )
    return out


def find_by_token(token: str):
    snaps = list(store.clans().where(filter=store.where("invite_token", "==", token)).limit(1).stream())
    if not snaps:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This invite link has been reset, or the clan is gone.")
    return snaps[0]


def invite_preview(member: Member, token: str) -> dict:
    snap = find_by_token(token)
    clan = snap.to_dict() or {}
    at = days.now()
    return {
        **clan_summary(snap.id, clan, at),
        "joined": store.member_ref(snap.id, member.uid).get().exists,
        "full": int(clan.get("member_count") or 0) >= clans.MAX_MEMBERS,
        "removed": member.uid in (clan.get("removed_ids") or []),
    }


def notifications_view(member: Member) -> dict:
    uid = member.uid
    at = days.now()
    rows = [
        (snap.id, snap.to_dict() or {})
        for snap in store.notifications(uid).where(filter=store.where("expires_at", ">", at)).stream()
    ]
    rows.sort(key=lambda row: row[1].get("updated_at") or at, reverse=True)
    rows = rows[:50]
    hidden = store.hidden_users(uid)
    actor_ids = {a for _, n in rows for a in n.get("actor_ids") or []} - hidden
    profiles = store.get_profiles(actor_ids)
    clan_ids = {n.get("clan_id") for _, n in rows if n.get("clan_id")}
    names = {
        snap.id: (snap.to_dict() or {}).get("name")
        for snap in (db().get_all([store.clan_ref(c) for c in clan_ids]) if clan_ids else [])
        if snap.exists
    }
    items = []
    for notification_id, n in rows:
        actors = [a for a in n.get("actor_ids") or [] if a not in hidden and a in profiles]
        last = n.get("last_actor_id")
        if last in actors:
            actors.remove(last)
            actors.insert(0, last)
        if not actors or n.get("clan_id") not in names:
            continue
        items.append(
            {
                "id": notification_id,
                "type": n.get("type"),
                "clan_id": n.get("clan_id"),
                "clan_name": names[n.get("clan_id")],
                "item_id": n.get("item_id"),
                "item_type": n.get("item_type") or "day",
                "actors": [store.person(a, profiles.get(a)) for a in actors[:3]],
                "actor_count": len(actors),
                "text": n.get("text"),
                "at": days.iso(n.get("updated_at")),
                "read": bool(n.get("read")),
            }
        )
    return {"items": items, "unread": sum(1 for item in items if not item["read"])}
