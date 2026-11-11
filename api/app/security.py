"""Request authentication.

Every route except /api/health requires a Firebase ID token from Google sign-in, sent as
`Authorization: Bearer <token>`. The token is verified with the Firebase Admin SDK.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import Depends, Header, HTTPException, status
from firebase_admin import auth as fb_auth

from . import firebase, store

ALLOWED_PROVIDERS = {"google.com"}
_CHALLENGE = {"WWW-Authenticate": "Bearer"}


@dataclass(frozen=True)
class Caller:
    uid: str
    name: str | None
    picture: str | None


@dataclass
class Member:
    """A signed-in caller who has finished onboarding."""

    caller: Caller
    profile: dict = field(default_factory=dict)

    @property
    def uid(self) -> str:
        return self.caller.uid

    @property
    def tz(self) -> str:
        return self.profile.get("timezone") or "UTC"

    @property
    def clan_ids(self) -> list[str]:
        return list(self.profile.get("clan_ids") or [])


def get_caller(authorization: str | None = Header(default=None)) -> Caller:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue.", headers=_CHALLENGE)
    token = authorization.split(" ", 1)[1].strip()
    if not token or len(token) > 4096:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue.", headers=_CHALLENGE)
    try:
        claims = fb_auth.verify_id_token(token, app=firebase.app(), clock_skew_seconds=30)
    except fb_auth.CertificateFetchError:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Sign-in check is unavailable. Try again.")
    except (ValueError, fb_auth.InvalidIdTokenError):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Your session expired. Sign in again.",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )
    provider = (claims.get("firebase") or {}).get("sign_in_provider")
    if provider not in ALLOWED_PROVIDERS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign in with Google to use CRUSH.")
    return Caller(uid=claims["uid"], name=claims.get("name"), picture=claims.get("picture"))


def get_member(caller: Caller = Depends(get_caller)) -> Member:
    snap = store.user_ref(caller.uid).get()
    if not snap.exists:
        raise HTTPException(status.HTTP_409_CONFLICT, "Finish setting up your profile first.")
    return Member(caller=caller, profile=snap.to_dict() or {})
