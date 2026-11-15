"""The Today screen: goals and check-ins. Goals are stored as commitments. Every write returns the fresh Today view."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from ..schemas import CheckinIn, CommitmentIn, IdPath, NoteIn
from ..security import Member, get_member
from ..services import checkins, commitments, views

router = APIRouter(prefix="/api", tags=["today"])


@router.get("/today")
def read_today(member: Member = Depends(get_member)) -> dict:
    return views.today_view(member)


@router.post("/commitments", status_code=status.HTTP_201_CREATED)
def add_commitment(body: CommitmentIn, member: Member = Depends(get_member)) -> dict:
    commitments.create(member, body)
    return views.today_view(member)


@router.put("/commitments/{commitment_id}")
def edit_commitment(commitment_id: IdPath, body: CommitmentIn, member: Member = Depends(get_member)) -> dict:
    commitments.update(member, commitment_id, body)
    return views.today_view(member)


@router.delete("/commitments/{commitment_id}")
def remove_commitment(commitment_id: IdPath, member: Member = Depends(get_member)) -> dict:
    commitments.delete(member, commitment_id)
    return views.today_view(member)


@router.post("/checkins")
def crush(body: CheckinIn, member: Member = Depends(get_member)) -> dict:
    checkins.check_in(member, body.commitment_id, body.note)
    return views.today_view(member)


@router.patch("/checkins/{commitment_id}")
def edit_note(commitment_id: IdPath, body: NoteIn, member: Member = Depends(get_member)) -> dict:
    checkins.edit_note(member, commitment_id, body.note)
    return views.today_view(member)


@router.delete("/checkins/{commitment_id}")
def undo(commitment_id: IdPath, member: Member = Depends(get_member)) -> dict:
    checkins.undo(member, commitment_id)
    return views.today_view(member)
