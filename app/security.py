import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi.concurrency import run_in_threadpool
from pwdlib import PasswordHash

from app.config import settings

_hasher = PasswordHash.recommended()  # argon2id with OWASP-level settings


async def hash_password(password: str) -> str:
    return await run_in_threadpool(_hasher.hash, password)


async def verify_password(password: str, hashed: str) -> bool:
    return await run_in_threadpool(_hasher.verify, password, hashed)

ALGORITHM = "HS256"
# Used when the email doesn't exist, so that case takes as long as a wrong password.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")


async def verify_password_or_dummy(password: str, hashed: str | None) -> bool:
    ok = await verify_password(password, hashed or _DUMMY_HASH)
    return ok and hashed is not None


def new_jti() -> str:
    return secrets.token_urlsafe(32)  # 43 random characters


def create_access_token(*, user_id: int, tenant_id: str, role: str, jti: str) -> tuple[str, datetime]:
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=settings.access_token_minutes)
    payload = {
        "sub": str(user_id),  # the spec says sub must be a string
        "tid": tenant_id,     # tenant: which company this token belongs to
        "role": role,
        "jti": jti,
        "iat": now,
        "exp": expires,       # PyJWT rejects the token after this automatically
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM), expires


def decode_access_token(token: str) -> dict:
    # algorithms=[...] is required: never let the token choose its own algorithm.
    return jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM],
                      options={"require": ["sub", "jti", "exp"]})