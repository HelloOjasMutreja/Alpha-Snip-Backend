from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import engine, get_db
from app.routers import auth, workspaces
from app.errors import register_error_handlers


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield                    # the app serves requests while paused here
    await engine.dispose()   # on shutdown, close every pooled connection


app = FastAPI(title="Snip API", lifespan=lifespan)
register_error_handlers(app)

DB = Annotated[AsyncSession, Depends(get_db)]


@app.get("/health")
async def health(db: DB):
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "up"}

app.include_router(workspaces.router)
app.include_router(auth.router)