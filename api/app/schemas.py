"""Request bodies. Text is cleaned of control characters, trimmed, and length-checked here."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from fastapi import Path
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, field_validator, model_validator

from . import days

Kind = Literal["build", "break"]
Category = Literal["fitness", "reading", "learning", "focus", "detox", "money", "mind", "quitting", "discipline", "other"]
ReactionKind = Literal["appreciate", "inspired", "proud", "keep_going", "welcome"]

ID_PATTERN = r"^[A-Za-z0-9_-]{1,200}$"
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _clean(value: object) -> object:
    if not isinstance(value, str):
        return value
    kept = "".join(ch for ch in value if ch == "\n" or (ord(ch) >= 32 and ord(ch) != 127))
    return re.sub(r"\n{3,}", "\n\n", kept).strip()


def _single_line(value: object) -> object:
    cleaned = _clean(value)
    return re.sub(r"\s+", " ", cleaned) if isinstance(cleaned, str) else cleaned


def Text(max_length: int, min_length: int = 0, single_line: bool = False):  # noqa: N802 - reads like a type
    return Annotated[
        str,
        BeforeValidator(_single_line if single_line else _clean),
        StringConstraints(min_length=min_length, max_length=max_length),
    ]


Id = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
IdPath = Annotated[str, Path(pattern=ID_PATTERN)]


def _check_hhmm(value: str | None) -> str | None:
    if value is not None and not _HHMM.match(value):
        raise ValueError("Use a 24-hour time like 07:30.")
    return value


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProfileIn(Body):
    display_name: Text(40, 1, single_line=True)
    timezone: str
    use_google_photo: bool = True

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str) -> str:
        if not days.is_valid_timezone(value):
            raise ValueError("Pick a time zone from the list.")
        return value


class ProfilePatch(Body):
    display_name: Text(40, 1, single_line=True) | None = None
    timezone: str | None = None
    use_google_photo: bool | None = None
    reminder_enabled: bool | None = None
    reminder_time: str | None = None
    cheers_push: bool | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str | None) -> str | None:
        if value is not None and not days.is_valid_timezone(value):
            raise ValueError("Pick a time zone from the list.")
        return value

    @field_validator("reminder_time")
    @classmethod
    def _reminder(cls, value: str | None) -> str | None:
        _check_hhmm(value)
        if value is not None and not ("07:00" <= value <= "21:45"):
            raise ValueError("Reminders can't fall in quiet hours (22:00 to 07:00).")
        return value


class CommitmentIn(Body):
    title: Text(60, 1, single_line=True)
    kind: Kind
    days: list[int] = Field(min_length=1, max_length=7)
    why: Text(140, single_line=True) = ""
    until: str | None = None
    clan_ids: list[Id] = Field(default_factory=list, max_length=5)

    @field_validator("days")
    @classmethod
    def _days(cls, value: list[int]) -> list[int]:
        if any(day < 1 or day > 7 for day in value):
            raise ValueError("Days run from 1 (Monday) to 7 (Sunday).")
        return sorted(set(value))

    @field_validator("clan_ids")
    @classmethod
    def _clans(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))

    @field_validator("until")
    @classmethod
    def _until(cls, value: str | None) -> str | None:
        return _check_hhmm(value)

    @model_validator(mode="after")
    def _until_only_for_break(self) -> "CommitmentIn":
        if self.kind == "build":
            self.until = None
        return self


class ClanSharesIn(Body):
    """Exactly which of the member's goals one clan sees. Empty shares nothing."""

    commitment_ids: list[Id] = Field(default_factory=list, max_length=100)

    @field_validator("commitment_ids")
    @classmethod
    def _unique(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class CheckinIn(Body):
    commitment_id: Id
    note: Text(280) = ""


class NoteIn(Body):
    note: Text(280)


class ClanIn(Body):
    name: Text(40, 2, single_line=True)
    description: Text(280) = ""
    category: Category
    # Every clan is invite-only. Older versions of the app still send this, so it's accepted
    # and ignored.
    visibility: Literal["public", "private"] | None = None


class TokenIn(Body):
    token: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{16,64}$")]


class ReactionIn(Body):
    kind: ReactionKind


class CommentIn(Body):
    body: Text(280, 1)


class EncourageIn(Body):
    recipient_id: Id
    message: Text(140, 1)


class BlockIn(Body):
    user_id: Id


class ReportIn(Body):
    clan_id: Id
    user_id: Id
    item_id: Id | None = None
    comment_id: Id | None = None
    reason: Text(280, 1)


class PushTokenIn(Body):
    token: Annotated[str, StringConstraints(min_length=1, max_length=4096, pattern=r"^\S+$")]
