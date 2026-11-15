"""One-off migration: every clan is invite-only now. Drop the fields public clans needed,
`visibility` and `name_lower` (Discover's search key). Safe to run more than once.

  gcloud run jobs execute crush-cleanup --args=-m,app.jobs.migrate_invite_only --wait \
    --region asia-south1 --project crush-ef46b
"""

from __future__ import annotations

import logging

from google.cloud import firestore

from .. import store

log = logging.getLogger("crush.migrate_invite_only")
OLD_FIELDS = ("visibility", "name_lower")


def run() -> dict[str, int]:
    counts = {"clans": 0, "updated": 0}
    for snap in store.clans().stream():
        counts["clans"] += 1
        clan = snap.to_dict() or {}
        updates = {field: firestore.DELETE_FIELD for field in OLD_FIELDS if field in clan}
        if updates:
            snap.reference.update(updates)
            counts["updated"] += 1
    return counts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    log.info("migrate_invite_only %s", run())


if __name__ == "__main__":
    main()
