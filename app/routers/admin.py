from datetime import datetime, timezone

from fastapi import APIRouter
from sqlalchemy import select, update

from app.db import DB
from app.deps import AdminUser
from app.errors import AppError
from app.models import Role, User, UserSession
from app.schemas import UserPatch, UserRow

router = APIRouter(prefix="/admin/users", tags=["admin"])


def row_status(u: User) -> str:
    if u.disabled_at:
        return "disabled"
    if u.activated_at:
        return "active"
    return "invite_sent"  # Step 10 refines this from the invites table


def to_row(u: User) -> UserRow:
    return UserRow(id=u.id, full_name=u.full_name, email=u.email, role=u.role.name,
                   status=row_status(u), last_login_at=u.last_login_at, created_at=u.created_at)


async def company_user(db: DB, admin: User, user_id: int) -> User:
    # Filter by the admin's company: another company's user is "not found", not "forbidden".
    user = await db.scalar(select(User).where(User.id == user_id, User.company_id == admin.company_id))
    if user is None:
        raise AppError(404, "USER_NOT_FOUND", "No such user in your company.")
    return user


@router.get("", response_model=list[UserRow])
async def list_users(admin: AdminUser, db: DB):
    users = await db.scalars(select(User).where(User.company_id == admin.company_id).order_by(User.created_at))
    return [to_row(u) for u in users]


@router.patch("/{user_id}", response_model=UserRow)
async def update_user(user_id: int, body: UserPatch, admin: AdminUser, db: DB):
    user = await company_user(db, admin, user_id)
    if user.id == admin.id:
        raise AppError(400, "CANNOT_CHANGE_SELF", "You can't change your own role or status.")
    now = datetime.now(timezone.utc)

    if body.role:
        user.role = await db.scalar(select(Role).where(Role.name == body.role))
    if body.status == "disabled" and user.disabled_at is None:
        user.disabled_at, user.disabled_by_id, user.disabled_reason = now, admin.id, body.reason
        # FRA5 / FRI8: end every open session right now.
        await db.execute(update(UserSession)
                         .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
                         .values(revoked_at=now))
    elif body.status == "active":
        user.disabled_at = user.disabled_by_id = user.disabled_reason = None

    await db.commit()
    return to_row(user)
