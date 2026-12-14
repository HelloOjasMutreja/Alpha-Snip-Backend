import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi.concurrency import run_in_threadpool
from pwdlib import PasswordHash

import hashlib
import hmac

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
        "typ": "access",
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM), expires


def decode_access_token(token: str) -> dict:
    claims = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM],
                        options={"require": ["sub", "jti", "exp", "typ"]})
    if claims["typ"] != "access":
        raise jwt.InvalidTokenError("not an access token")
    return claims

CHALLENGE_MINUTES = 15


def new_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"  # 000000–999999, from a secure random source


def hash_otp(user_id: int, code: str) -> str:
    msg = f"{user_id}:{code}".encode()
    return hmac.new(settings.jwt_secret.encode(), msg, hashlib.sha256).hexdigest()  # 64 hex chars


def otp_matches(user_id: int, code: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_otp(user_id, code), stored_hash)


def create_challenge(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "typ": "login_challenge", "iat": now,
               "exp": now + timedelta(minutes=CHALLENGE_MINUTES)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def read_challenge(token: str) -> int | None:
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM],
                            options={"require": ["sub", "exp", "typ"]})
    except jwt.InvalidTokenError:
        return None
    if claims["typ"] != "login_challenge":
        return None
    return int(claims["sub"])


# ---- link tokens (invites) ----
def hash_link_token(token: str) -> str:
    # The token is 256 random bits, so a plain SHA-256 is enough: there is nothing to guess.
    return hashlib.sha256(token.encode()).hexdigest()


def new_link_token() -> tuple[str, str]:
    """Returns (token for the email link, hash for the database)."""
    token = secrets.token_urlsafe(32)
    return token, hash_link_token(token)
