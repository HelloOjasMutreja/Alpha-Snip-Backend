from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.db import DB
from app.deps import AdminUser
from app.errors import AppError
from app.models import Invite, Role, User, UserSession
from app.routers.invites import issue_invite, newest_invite
from app.schemas import InviteIn, UserPatch, UserRow

router = APIRouter(prefix="/admin/users", tags=["admin"])

MAX_INVITES_PER_DAY = 6  # the first invite + 5 resends


def row_status(u: User, invite: Invite | None) -> str:
    if u.disabled_at:
        return "disabled"
    if u.activated_at:
        return "active"
    if invite is None or invite.revoked_at:
        return "invite_revoked"
    if invite.expires_at <= datetime.now(timezone.utc):
        return "invite_expired"
    return "invite_sent"


def to_row(u: User, invite: Invite | None = None) -> UserRow:
    return UserRow(id=u.id, full_name=u.full_name, email=u.email, role=u.role.name,
                   status=row_status(u, invite), last_login_at=u.last_login_at, created_at=u.created_at)


async def company_user(db: DB, admin: User, user_id: int) -> User:
    # Filter by the admin's company: another company's user is "not found", not "forbidden".
    user = await db.scalar(select(User).where(User.id == user_id, User.company_id == admin.company_id))
    if user is None:
        raise AppError(404, "USER_NOT_FOUND", "No such user in your company.")
    return user


@router.get("", response_model=list[UserRow])
async def list_users(admin: AdminUser, db: DB):
    users = await db.scalars(select(User).where(User.company_id == admin.company_id).order_by(User.created_at))
    invites = await db.scalars(
        select(Invite).join(User, User.id == Invite.user_id)
        .where(User.company_id == admin.company_id).order_by(Invite.id)
    )
    newest = {i.user_id: i for i in invites}  # ordered by id, so later (newer) rows win
    return [to_row(u, newest.get(u.id)) for u in users]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=UserRow)
async def invite_user(body: InviteIn, admin: AdminUser, db: DB):
    company = admin.company
    if body.email.split("@")[1] != company.email_domain:
        raise AppError(422, "WRONG_DOMAIN", f"Invites can only go to @{company.email_domain} addresses.",
                       {"email": f"Use an @{company.email_domain} address."})

    role = await db.scalar(select(Role).where(Role.name == body.role))
    user = User(company_id=company.id, role=role, full_name=body.full_name.strip(), email=body.email,
                invited_by_id=admin.id)
    db.add(user)
    try:
        await db.flush()  # sends the INSERT now so user.id exists; still inside the transaction
    except IntegrityError:
        await db.rollback()
        raise AppError(409, "USER_EXISTS", "Someone with that email is already on Snip.",
                       {"email": "This person is already on Snip."})

    invite = await issue_invite(db, user=user, company=company, sent_by=admin,
                                hours=body.expires_hours, note=body.note)
    await db.commit()
    await db.refresh(user)
    return to_row(user, invite)


@router.post("/{user_id}/resend", response_model=UserRow)
async def resend_invite(user_id: int, admin: AdminUser, db: DB):
    """Also used for "Invite again" after a revoke. The new link replaces every older one."""
    user = await company_user(db, admin, user_id)
    if user.activated_at or user.disabled_at:
        raise AppError(409, "NOT_INVITABLE", "Only people who haven't joined yet can be sent an invite.")

    since = datetime.now(timezone.utc) - timedelta(days=1)
    sent_today = await db.scalar(
        select(func.count()).select_from(Invite).where(Invite.user_id == user.id, Invite.created_at > since)
    )
    if sent_today >= MAX_INVITES_PER_DAY:
        raise AppError(429, "RESEND_LIMIT", "This person has had 5 new links today. Try again tomorrow.")

    last = await newest_invite(db, user.id)
    hours = round((last.expires_at - last.created_at).total_seconds() / 3600) if last else 48
    invite = await issue_invite(db, user=user, company=admin.company, sent_by=admin, hours=hours,
                                note=last.note if last else None)
    await db.commit()
    return to_row(user, invite)


@router.post("/{user_id}/revoke", response_model=UserRow)
async def revoke_invite(user_id: int, admin: AdminUser, db: DB):
    user = await company_user(db, admin, user_id)
    invite = await newest_invite(db, user.id)
    if user.activated_at or invite is None or invite.used_at or invite.revoked_at:
        raise AppError(409, "NOTHING_TO_REVOKE", "There is no open invite to revoke.")
    invite.revoked_at = datetime.now(timezone.utc)
    await db.commit()
    return to_row(user, invite)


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
        # End every open session right now.
        await db.execute(update(UserSession)
                         .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
                         .values(revoked_at=now))
    elif body.status == "active":
        user.disabled_at = user.disabled_by_id = user.disabled_reason = None

    await db.commit()
    return to_row(user, await newest_invite(db, user.id))
