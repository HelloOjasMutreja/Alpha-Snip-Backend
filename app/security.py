from fastapi.concurrency import run_in_threadpool
from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()  # argon2id with OWASP-level settings


async def hash_password(password: str) -> str:
    return await run_in_threadpool(_hasher.hash, password)


async def verify_password(password: str, hashed: str) -> bool:
    return await run_in_threadpool(_hasher.verify, password, hashed)