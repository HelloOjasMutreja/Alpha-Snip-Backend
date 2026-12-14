"""Magic-link invites.

An admin invites someone (routers/admin.py calls issue_invite). The email holds a link with a random
token; only its SHA-256 hash is stored. Opening the link shows the set-password page; accepting it
activates the account and signs the person in. No code is asked: the link proves they own the inbox.

Rules:
- one invites row per email sent; the newest row for a user is the only one that works
  (a resend "replaces" every older link)
- a link works once (used_at), can be revoked (revoked_at) and expires (expires_at)
"""
from datetime import datetime, timedelta, timezone
from html import escape

from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from app.config import settings
from app.db import DB
from app.errors import AppError
from app.mailer import send_email
from app.models import Company, Invite, User
from app.routers.auth import start_session
from app.schemas import AcceptIn, InviteInfo, TokenOut, password_problems
from app.security import hash_link_token, hash_password, new_link_token

router = APIRouter(prefix="/invites", tags=["invites"])

EXPIRY_WORDS = {24: "24 hours", 48: "48 hours", 168: "7 days"}

GONE = {
    "INVITE_USED": "This invite link was already used. Sign in instead, or ask your admin for a new link.",
    "INVITE_REPLACED": "This invite link was already replaced by a newer one. Use the link in your most recent invite email.",
    "INVITE_REVOKED": "This invite was revoked. Ask your admin to invite you again.",
    "INVITE_EXPIRED": "This invite link has expired. Ask your admin to resend it.",
    "ACCOUNT_DISABLED": "This account has been disabled. Contact your admin.",
}


async def issue_invite(db: DB, *, user: User, company: Company, sent_by: User, hours: int,
                       note: str | None) -> Invite:
    """Create a new invite row and email its link. The caller commits."""
    token, token_hash = new_link_token()
    invite = Invite(user_id=user.id, token_hash=token_hash, sent_by_id=sent_by.id, note=note,
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=hours))
    db.add(invite)

    link = f"{settings.app_url}/invite/{token}"
    expiry = EXPIRY_WORDS.get(hours, f"{hours} hours")
    note_text = f'\nNote from {sent_by.full_name}: "{note}"\n' if note else ""
    text = (
        f"Hi {user.full_name},\n\n{sent_by.full_name} invited you to join {company.name} on Snip "
        f"as a {user.role.name}.\n{note_text}\nSet your password to get started:\n{link}\n\n"
        f"This link works once and expires in {expiry}. If you weren't expecting it, ignore this email.\n\n"
        "Snip · Chennai, India"
    )
    # Every variable is escaped: nothing a user typed is ever rendered as HTML.
    note_html = (f"<p style='border-left:3px solid #c7d2fe;padding-left:12px;color:#334155'>"
                 f"&ldquo;{escape(note)}&rdquo; &mdash; {escape(sent_by.full_name)}</p>") if note else ""
    html = (
        f"<p>Hi {escape(user.full_name)},</p>"
        f"<p><b>{escape(sent_by.full_name)}</b> invited you to join <b>{escape(company.name)}</b> on Snip "
        f"as a <b>{escape(user.role.name)}</b>.</p>{note_html}"
        f"<p><a href='{escape(link)}' style='display:inline-block;background:#4338ca;color:#fff;padding:12px 20px;"
        f"border-radius:8px;text-decoration:none;font-weight:600'>Set your password</a></p>"
        f"<p style='color:#64748b'>This link works once and expires in {expiry}.<br>"
        f"Button not working? Paste this into your browser: {escape(link)}</p>"
        "<p style='color:#94a3b8;font-size:12px'>Snip · Chennai, India</p>"
    )
    await send_email(user.email, f"{sent_by.full_name} invited you to {company.name} on Snip", text, html)
    return invite


async def newest_invite(db: DB, user_id: int) -> Invite | None:
    return await db.scalar(select(Invite).where(Invite.user_id == user_id).order_by(Invite.id.desc()).limit(1))


async def check_invite(db: DB, token: str, *, lock: bool = False) -> tuple[Invite, User]:
    """Find the invite behind a link, or raise the error that says exactly what is wrong with it."""
    query = select(Invite).where(Invite.token_hash == hash_link_token(token))
    invite = await db.scalar(query.with_for_update() if lock else query)
    if invite is None:
        raise AppError(404, "INVITE_NOT_FOUND", "We don't recognise this invite link. Check you copied all of it.")

    user = await db.scalar(select(User).options(joinedload(User.company)).where(User.id == invite.user_id))
    newest_id = await db.scalar(select(func.max(Invite.id)).where(Invite.user_id == user.id))

    if user.disabled_at is not None:
        problem = "ACCOUNT_DISABLED"
    elif invite.used_at is not None:
        problem = "INVITE_USED"
    elif invite.id != newest_id:
        problem = "INVITE_REPLACED"
    elif invite.revoked_at is not None:
        problem = "INVITE_REVOKED"
    elif invite.expires_at <= datetime.now(timezone.utc):
        problem = "INVITE_EXPIRED"
    else:
        return invite, user
    raise AppError(410, problem, GONE[problem])


@router.get("/{token}", response_model=InviteInfo)
async def open_invite(token: str, db: DB):
    invite, user = await check_invite(db, token)
    inviter = await db.get(User, invite.sent_by_id) if invite.sent_by_id else None
    return InviteInfo(email=user.email, full_name=user.full_name, company_name=user.company.name,
                      role=user.role.name, invited_by=inviter.full_name if inviter else None,
                      expires_at=invite.expires_at)


@router.post("/{token}/accept", response_model=TokenOut)
async def accept_invite(token: str, body: AcceptIn, db: DB):
    # lock=True: two clicks at the same moment can't both use the link.
    invite, user = await check_invite(db, token, lock=True)

    problems = password_problems(body.password, name=user.full_name, email=user.email)
    if problems:
        raise AppError(422, "VALIDATION_ERROR", "Some fields need fixing.",
                       {"password": "password needs: " + ", ".join(problems)})

    now = datetime.now(timezone.utc)
    user.password_hash = await hash_password(body.password)
    user.activated_at = now
    invite.used_at = now
    return await start_session(db, user)  # commits everything in one transaction
