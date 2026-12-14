from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from app.config import settings

engine = create_async_engine(settings.database_url, pool_size=20)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session

DB = Annotated[AsyncSession, Depends(get_db)]


# ---- row-level security context ----
# Postgres policies (see the "row level security" migration) read these settings to decide which rows
# a query may see or change. set_config(..., true) is *transaction-local*: it disappears at COMMIT, so a
# pooled connection never carries one user's identity into the next request.

SET_IDENTITY = text(
    "SELECT set_config('app.company_id', :company_id, true), set_config('app.user_id', :user_id, true),"
    " set_config('app.role', :role, true), set_config('app.system', :system, true)"
)


@event.listens_for(Session, "after_begin")
def _apply_identity(session: Session, transaction, connection) -> None:
    """Re-apply the identity at the start of every transaction (a request can commit several times)."""
    identity = session.info.get("identity")
    if identity:
        connection.execute(SET_IDENTITY, identity)


async def use_identity(db: AsyncSession, *, company_id: int | None = None, user_id: int | None = None,
                       role: str = "", system: bool = False) -> None:
    identity = {"company_id": str(company_id or ""), "user_id": str(user_id or ""), "role": role,
                "system": "on" if system else ""}
    db.info["identity"] = identity       # for the transactions that start later in this request
    await db.execute(SET_IDENTITY, identity)  # and for the one already running
