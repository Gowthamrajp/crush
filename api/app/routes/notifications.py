"""In-app notifications from today and yesterday."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from .. import store
from ..firebase import db
from ..security import Member, get_member
from ..services import views

router = APIRouter(prefix="/api", tags=["notifications"])


@router.get("/notifications")
def list_notifications(member: Member = Depends(get_member)) -> dict:
    return views.notifications_view(member)


@router.post("/notifications/read", status_code=status.HTTP_204_NO_CONTENT)
def mark_read(member: Member = Depends(get_member)) -> Response:
    unread = list(store.notifications(member.uid).where(filter=store.where("read", "==", False)).limit(200).stream())
    if unread:
        batch = db().batch()
        for snap in unread:
            batch.update(snap.reference, {"read": True})
        batch.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
