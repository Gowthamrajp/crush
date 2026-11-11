"""Send the daily reminder. Runs every 15 minutes.

A member gets "Still time to crush today." when their chosen time falls in the last 15
minutes, they have something scheduled today that isn't crushed yet, and it isn't quiet hours.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from .. import days, store
from ..firebase import db
from ..services import push

log = logging.getLogger("crush.reminders")
WINDOW = timedelta(minutes=15)


def _has_pending(uid: str, today) -> bool:
    due = [cid for cid, c in store.my_commitments(uid) if today.isoweekday() in (c.get("days") or [])]
    if not due:
        return False
    snaps = db().get_all([store.checkin_ref(cid, today.isoformat()) for cid in due])
    return sum(1 for snap in snaps if snap.exists) < len(due)


def run() -> int:
    at = days.now()
    sent = 0
    for snap in store.users().where(filter=store.where("reminder_enabled", "==", True)).stream():
        profile = snap.to_dict() or {}
        tz = profile.get("timezone") or "UTC"
        try:
            today = days.today(tz, at)
            remind_at = days.at_local_time(today, profile.get("reminder_time") or "20:00", tz)
        except Exception:
            continue
        if not (at - WINDOW < remind_at <= at) or days.in_quiet_hours(tz, at):
            continue
        if not _has_pending(snap.id, today):
            continue
        push.send(
            snap.id,
            title="Still time to crush today.",
            body="Your commitments for today are waiting.",
            link="/",
            tag="daily-reminder",
            kind="reminder",
        )
        sent += 1
    return sent


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    log.info("reminders sent: %d", run())


if __name__ == "__main__":
    main()
