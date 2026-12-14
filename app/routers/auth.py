from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app.config import settings
from app.db import DB
from app.deps import CurrentSession, CurrentUser
from app.errors import AppError
from app.mailer import send_email
from app.models import Company, LoginOtp, Role, User, UserSession
from app.schemas import (ChallengeIn, LoginChallengeOut, LoginIn, MeOut, SignupIn, SignupOut,
                         TokenOut, VerifyIn)
from app.security import (create_access_token, create_challenge, hash_otp, hash_password, new_jti,
                          new_otp, otp_matches, read_challenge, verify_password_or_dummy)

router = APIRouter(prefix="/auth", tags=["auth"])

BAD_LOGIN = AppError(401, "INVALID_CREDENTIALS", "That email and password don't match.")
BAD_CHALLENGE = AppError(401, "CHALLENGE_INVALID", "Your sign-in attempt expired. Enter your password again.")
DISABLED = AppError(403, "ACCOUNT_DISABLED", "Your account has been disabled. Contact your admin.")


def mask_email(email: str) -> str:
    name, domain = email.split("@", 1)
    return f"{name[0]}•••@{domain}"


async def send_login_code(db: DB, user: User, *, enforce_cooldown: bool) -> LoginChallengeOut:
    if enforce_cooldown:
        last = await db.scalar(select(LoginOtp.created_at).where(LoginOtp.user_id == user.id))
        if last and datetime.now(timezone.utc) - last < timedelta(seconds=settings.otp_resend_seconds):
            raise AppError(429, "OTP_RESEND_TOO_SOON", "Wait a few seconds before asking for another code.")

    code = new_otp()
    stmt = pg_insert(LoginOtp).values(
        user_id=user.id,
        code_hash=hash_otp(user.id, code),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=settings.otp_minutes),
    )
    stmt = stmt.on_conflict_do_update(          # one live code per user: replace the old one
        index_elements=[LoginOtp.user_id],
        set_={"code_hash": stmt.excluded.code_hash, "expires_at": stmt.excluded.expires_at,
              "attempts": 0, "created_at": func.now()},
    )
    await db.execute(stmt)

    await send_email(   # before commit: if this fails, the new code is never saved
        user.email,
        "Your Snip sign-in code",
        f"Your Snip sign-in code is {code}.\n\nIt expires in {settings.otp_minutes} minutes.\n"
        "If you didn't just try to sign in, someone knows your password: change it.",
        f"<p>Your Snip sign-in code is</p><p style='font-size:28px;font-weight:700;letter-spacing:4px'>{code}</p>"
        f"<p>It expires in {settings.otp_minutes} minutes. If you didn't just try to sign in, "
        "someone knows your password: change it.</p>",
    )
    await db.commit()

    return LoginChallengeOut(
        challenge=create_challenge(user.id),
        sent_to=mask_email(user.email),
        expires_in=settings.otp_minutes * 60,
        resend_in=settings.otp_resend_seconds,
    )


async def start_session(db: DB, user: User) -> TokenOut:
    """What Step 6's login did at the end, now only reached after a correct code."""
    jti = new_jti()
    token, expires = create_access_token(
        user_id=user.id, tenant_id=str(user.company.tenant_id), role=user.role.name, jti=jti
    )
    db.add(UserSession(user_id=user.id, jti=jti, expires_at=expires))
    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()
    return TokenOut(access_token=token, expires_in=settings.access_token_minutes * 60)


@router.post("/login", response_model=LoginChallengeOut)
async def login(body: LoginIn, db: DB):
    user = await db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    ok = await verify_password_or_dummy(body.password, user.password_hash if user else None)
    if not user or not ok:
        raise BAD_LOGIN
    if user.disabled_at is not None:
        raise DISABLED
    return await send_login_code(db, user, enforce_cooldown=False)  # the password was just proven


@router.post("/login/resend", response_model=LoginChallengeOut)
async def resend_login_code(body: ChallengeIn, db: DB):
    user_id = read_challenge(body.challenge)
    user = await db.get(User, user_id) if user_id else None
    if user is None:
        raise BAD_CHALLENGE
    if user.disabled_at is not None:
        raise DISABLED
    return await send_login_code(db, user, enforce_cooldown=True)


@router.post("/login/verify", response_model=TokenOut)
async def verify_login_code(body: VerifyIn, db: DB):
    user_id = read_challenge(body.challenge)
    if user_id is None:
        raise BAD_CHALLENGE

    # FOR UPDATE: lock the row so two guesses at the same moment can't both use attempt #4.
    otp = await db.scalar(select(LoginOtp).where(LoginOtp.user_id == user_id).with_for_update())
    if otp is None:  # already used, locked out, or never sent
        raise BAD_CHALLENGE
    if otp.expires_at <= datetime.now(timezone.utc):
        raise AppError(400, "OTP_EXPIRED", "That code has expired. Send a new one.")

    if not otp_matches(user_id, body.code, otp.code_hash):
        otp.attempts += 1
        if otp.attempts > settings.otp_max_attempts:      # AC2: the 6th wrong code kills it
            await db.delete(otp)
            await db.commit()
            raise AppError(429, "OTP_LOCKED", "Too many wrong codes. Sign in again to get a new one.")
        await db.commit()
        left = settings.otp_max_attempts - otp.attempts + 1
        raise AppError(400, "OTP_INVALID", f"That code isn't right. {left} {'try' if left == 1 else 'tries'} left.")

    await db.delete(otp)  # a code works once
    user = await db.scalar(select(User).options(joinedload(User.company)).where(User.id == user_id))
    if user is None or user.disabled_at is not None:
        raise DISABLED
    return await start_session(db, user)


@router.get("/me", response_model=MeOut)
async def me(user: CurrentUser):
    return MeOut(id=user.id, full_name=user.full_name, email=user.email, role=user.role.name,
                 status=user.status, workspace=user.company.name, tenant_id=user.company.tenant_id,
                 last_login_at=user.last_login_at)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(session: CurrentSession, db: DB):
    session.revoked_at = datetime.now(timezone.utc)
    await db.commit()


@router.post("/signup", status_code=status.HTTP_201_CREATED, response_model=SignupOut)
async def signup(body: SignupIn, db: DB):
    # FRT1 / AC1: one company per domain, and a generic message pointing to the admin.
    if await db.scalar(select(Company.id).where(Company.email_domain == body.email_domain)):
        raise AppError(409, "DOMAIN_TAKEN", "Your company is already on Snip. Ask your admin to send you an invite.")

    admin_role = await db.scalar(select(Role).where(Role.name == "admin"))
    company = Company(name=body.company_name.strip(), email_domain=body.email_domain)
    admin = User(
        company=company, role=admin_role, full_name=body.full_name.strip(), email=body.email,
        password_hash=await hash_password(body.password), activated_at=datetime.now(timezone.utc),
    )
    db.add_all([company, admin])
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise AppError(409, "SIGNUP_CONFLICT", "That company name or email is already in use.")
    await db.refresh(company)
    await db.refresh(admin)
    return SignupOut(tenant_id=company.tenant_id, company_name=company.name, email_domain=company.email_domain,
                     admin_id=admin.id, admin_email=admin.email, admin_status=admin.status)
