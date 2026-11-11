"""Delete everything past its expiry. Runs every 15 minutes.

Reads already hide expired records, and Firestore TTL policies are a backstop, but TTL can
take up to a day. This job keeps the "nothing older than yesterday" promise within minutes.
Feed items hold their reactions and comments, so deleting an item deletes those too.
"""

from __future__ import annotations

import logging

from .. import days, store
from ..firebase import db

log = logging.getLogger("crush.cleanup")


def run() -> dict[str, int]:
    at = days.now()
    expired = lambda query: query.where(filter=store.where("expires_at", "<=", at))  # noqa: E731
    counts = {
        "feed": store.delete_query(expired(db().collection_group("feed"))),
        "notifications": store.delete_query(expired(db().collection_group("notifications"))),
        "checkins": store.delete_query(expired(store.checkins())),
        "reports": store.delete_query(expired(store.reports())),
        "rate_limits": store.delete_query(expired(store.rate_limits())),
    }
    return counts


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    counts = run()
    log.info("deleted %s", ", ".join(f"{name}={count}" for name, count in counts.items()))


if __name__ == "__main__":
    main()
