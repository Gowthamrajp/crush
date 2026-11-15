"""One-off migration: move each goal's sharing from its old `clan_ids` list into
commitment_shares documents. Safe to run more than once.

Run it once, right after deploying the API that reads share documents:

  gcloud run jobs execute crush-cleanup --args=-m,app.jobs.migrate_shares --wait \
    --region asia-south1 --project crush-ef46b

A share is created only where the goal's owner is still in the clan. Each share starts on the
day the goal was created, so the clan keeps seeing exactly what it saw before.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from google.cloud import firestore

from .. import days, store
from ..firebase import db
from ..security import Caller, Member
from ..services import clans

log = logging.getLogger("crush.migrate_shares")


def _migrate(ref) -> int | None:
    @firestore.transactional
    def txn(tx) -> int | None:
        snap = ref.get(transaction=tx)
        goal = snap.to_dict() or {}
        if not snap.exists or "clan_ids" not in goal:
            return None
        uid = goal.get("user_id") or ""
        clan_ids = [c for c in dict.fromkeys(goal.get("clan_ids") or []) if c]
        tz = (store.user_ref(uid).get(transaction=tx).to_dict() or {}).get("timezone") or "UTC"
        created = goal.get("created_at")
        shared_on = (days.today(tz, created) if created else days.today(tz) - timedelta(days=1)).isoformat()
        members = db().get_all([store.member_ref(c, uid) for c in clan_ids], transaction=tx) if clan_ids else []
        in_clan = {m.reference.parent.parent.id for m in members if m.exists}
        existing = db().get_all([store.share_ref(ref.id, c) for c in in_clan], transaction=tx) if in_clan else []
        already = {s.get("clan_id") for s in existing if s.exists}
        created_count = 0
        for clan_id in in_clan - already:
            tx.set(store.share_ref(ref.id, clan_id), {"user_id": uid, "commitment_id": ref.id, "clan_id": clan_id, "shared_on": shared_on})
            created_count += 1
        tx.update(ref, {"clan_ids": firestore.DELETE_FIELD})
        return created_count

    return txn(db().transaction())


def run() -> dict[str, int]:
    counts = {"goals": 0, "migrated": 0, "shares_created": 0}
    touched: dict[str, set[str]] = {}
    for snap in store.commitments().stream():
        counts["goals"] += 1
        created = _migrate(snap.reference)
        if created is not None:
            counts["migrated"] += 1
            counts["shares_created"] += created
            touched.setdefault((snap.to_dict() or {}).get("user_id") or "", set()).update((snap.to_dict() or {}).get("clan_ids") or [])
    # Check-ins made between the API deploy and this run saw no shares yet. Bring each
    # member's day cards and schedules in line with what their clans can now see.
    for uid, clan_ids in touched.items():
        profile = store.user_ref(uid).get().to_dict() if uid else None
        if not profile or not clan_ids:
            continue
        member = Member(caller=Caller(uid=uid, name=None, picture=None), profile=profile)
        clans.sync_schedule(uid, member.tz, clan_ids)
        clans.refresh_day_cards(member, clan_ids)
    return counts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    log.info("migrate_shares %s", run())


if __name__ == "__main__":
    main()
