'''Who is making this request: the session cookie, resolved against Postgres.

The credential is the opaque token `AuthService.create_session` already issues, held in
an HttpOnly cookie. Nothing readable by page script carries it, and a row in
`auth_sessions` can be revoked immediately, which is the property that made sessions
opaque tokens rather than JWTs in the first place.
'''

from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request, Response

from app.config import AUTH_REFRESH_EXPIRES_DAYS, COOKIE_SECURE
from backend.auth.repository import UserRecord
from backend.auth.service import AuthService

SESSION_COOKIE = "chemsafe_session"
AUTH_SERVICE = AuthService()


def _is_https(request: Request) -> bool:
    forwarded = request.headers.get("x-forwarded-proto", "")
    return request.url.scheme == "https" or forwarded.split(",")[0].strip() == "https"


def set_session_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=AUTH_REFRESH_EXPIRES_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=COOKIE_SECURE or _is_https(request),
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


async def optional_user(request: Request) -> Optional[UserRecord]:
    '''The signed-in user, or None. Used by pages, which redirect rather than fail.

    Parameters:
    ---------
    request (Request): the incoming request.

    Returns:
    ----------
    user (UserRecord): the account behind the session cookie, or None.
    '''

    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    return await AUTH_SERVICE.restore_session(token)


async def require_user(request: Request) -> UserRecord:
    '''The signed-in user; a 401 otherwise. Used by every `/api` route but sign-in.

    Parameters:
    ---------
    request (Request): the incoming request.

    Returns:
    ----------
    user (UserRecord): the account behind the session cookie.
    '''

    user = await optional_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Sign in to continue.")
    return user


__all__ = [
    "AUTH_SERVICE",
    "SESSION_COOKIE",
    "clear_session_cookie",
    "optional_user",
    "require_user",
    "set_session_cookie",
]
