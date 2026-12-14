from datetime import datetime, timezone
from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.db import DB, use_identity
from app.errors import AppError
from app.models import User, UserSession
from app.security import decode_access_token

bearer = HTTPBearer(auto_error=False)  # we raise our own error shape instead of FastAPI's


async def get_current_session(
    db: DB,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> UserSession:
    if creds is None:
        raise AppError(401, "NOT_AUTHENTICATED", "Sign in to continue.")
    try:
        claims = decode_access_token(creds.credentials)
    except jwt.ExpiredSignatureError:
        raise AppError(401, "TOKEN_EXPIRED", "Your session has expired. Sign in again.")
    except jwt.InvalidTokenError:
        raise AppError(401, "INVALID_TOKEN", "Sign in to continue.")

    row = (await db.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .options(joinedload(User.company))  # async: load it now, it can't be lazy-loaded later
        .where(UserSession.jti == claims["jti"])
    )).first()

    if row is None:
        raise AppError(401, "INVALID_TOKEN", "Sign in to continue.")
    session, user = row
    if session.revoked_at is not None or session.expires_at <= datetime.now(timezone.utc):
        raise AppError(401, "SESSION_REVOKED", "You were signed out. Sign in again.")
    if user.disabled_at is not None:
        raise AppError(401, "ACCOUNT_DISABLED", "Your account has been disabled. Contact your admin.")

    session.user = user  # attach it so the routes can use it
    # Tell Postgres who is asking: row-level security filters every query from here on.
    await use_identity(db, company_id=user.company_id, user_id=user.id, role=user.role.name)
    return session


async def get_current_user(session: Annotated[UserSession, Depends(get_current_session)]) -> User:
    return session.user


CurrentUser = Annotated[User, Depends(get_current_user)]
CurrentSession = Annotated[UserSession, Depends(get_current_session)]

def require_role(*roles: str):
    """A dependency *factory*: require_role("admin") builds a new dependency function."""
    async def check(user: CurrentUser) -> User:
        if user.role.name not in roles:
            raise AppError(403, "FORBIDDEN", "You don't have permission to do that.")
        return user
    return Depends(check)


AdminUser = Annotated[User, require_role("admin")]