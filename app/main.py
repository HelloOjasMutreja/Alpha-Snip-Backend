from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from app.db import DB, engine
from app.errors import register_error_handlers
from app.routers import admin, auth, google, invites, links, redirect, shares, workspaces


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield                    # the app serves requests while paused here
    await engine.dispose()   # on shutdown, close every pooled connection


app = FastAPI(title="Snip API", lifespan=lifespan)
register_error_handlers(app)


@app.get("/health")
async def health(db: DB):
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "up"}


app.include_router(auth.router)
app.include_router(google.router)
app.include_router(admin.router)
app.include_router(invites.router)
app.include_router(workspaces.router)
app.include_router(links.router)
app.include_router(shares.router)
app.include_router(redirect.router)  # last: /{code} catches anything not matched above
