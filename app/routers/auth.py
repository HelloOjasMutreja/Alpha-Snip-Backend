from datetime import datetime, timezone

from fastapi import APIRouter, status
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from app.db import DB
from app.deps import CurrentSession, CurrentUser
from app.errors import AppError
from app.models import User, UserSession
from app.schemas import LoginIn, MeOut, TokenOut
from app.security import create_access_token, new_jti, verify_password_or_dummy

router = APIRouter(prefix="/auth", tags=["auth"])

BAD_LOGIN = AppError(401, "INVALID_CREDENTIALS", "That email and password don't match.")


@router.post("/login", response_model=TokenOut)
async def login(body: LoginIn, db: DB):
    user = await db.scalar(
        select(User)
        .options(joinedload(User.company))
        .where(func.lower(User.company_email) == body.email.lower())
    )
    ok = await verify_password_or_dummy(body.password, user.password_hash if user else None)
    if not user or not ok:
        raise BAD_LOGIN
    if user.disabled_at is not None:  # only revealed after a correct password
        raise AppError(403, "ACCOUNT_DISABLED", "Your account has been disabled. Contact your admin.")

    # Step 8 will stop here and email a code first. For now: issue the token.
    jti = new_jti()
    token, expires = create_access_token(
        user_id=user.id, tenant_id=str(user.company.tenant_id), role=user.role.name, jti=jti
    )
    db.add(UserSession(user_id=user.id, jti=jti, expires_at=expires))
    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()

    return TokenOut(access_token=token, expires_in=int((expires - datetime.now(timezone.utc)).total_seconds()))


@router.get("/me", response_model=MeOut)
async def me(user: CurrentUser):
    return MeOut(
        id=user.id, username=user.username, full_name=user.full_name,
        company_email=user.company_email, personal_email=user.personal_email,
        role=user.role.name, status=user.status,
        workspace=user.company.name, tenant_id=user.company.tenant_id,
        last_login_at=user.last_login_at,
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(session: CurrentSession, db: DB):
    session.revoked_at = datetime.now(timezone.utc)
    await db.commit()