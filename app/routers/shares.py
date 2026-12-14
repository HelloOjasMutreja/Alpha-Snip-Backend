"""Sharing one link with one Viewer (the "single-link share").

The link's owner, or a Coordinator in its workspace, can share it with an *active* Viewer of the same
company. Every share has an end date (default 30 days). Expired shares stop working on their own:
the visibility check compares expires_at with now(), so no clean-up job is needed.
"""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, status
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased

from app.db import DB
from app.deps import CurrentUser
from app.errors import AppError
from app.models import Link, LinkShare, User
from app.routers.links import find_link, to_out
from app.schemas import ShareIn, ShareOut, SharedLinkOut

router = APIRouter(tags=["shares"])

DEFAULT_DAYS = 30


@router.get("/links/{link_id}/shares", response_model=list[ShareOut])
async def list_shares(link_id: int, user: CurrentUser, db: DB):
    link = await find_link(db, user, link_id, for_edit=True)
    viewer, sharer = aliased(User), aliased(User)
    rows = (await db.execute(
        select(LinkShare, viewer, sharer.full_name)
        .join(viewer, viewer.id == LinkShare.user_id)
        .outerjoin(sharer, sharer.id == LinkShare.shared_by_id)
        .where(LinkShare.link_id == link.id, LinkShare.expires_at > func.now())
        .order_by(viewer.full_name)
    )).all()
    return [ShareOut(user_id=v.id, full_name=v.full_name, email=v.email, shared_by=by, expires_at=s.expires_at)
            for s, v, by in rows]


@router.post("/links/{link_id}/shares", status_code=status.HTTP_201_CREATED, response_model=ShareOut)
async def share_link(link_id: int, body: ShareIn, user: CurrentUser, db: DB):
    link = await find_link(db, user, link_id, for_edit=True)   # owner, or a Coordinator in its workspace

    viewer = await db.scalar(select(User).where(User.id == body.user_id, User.company_id == user.company_id))
    if viewer is None or viewer.role.name != "viewer":
        raise AppError(422, "NOT_A_VIEWER", "Single links can only be shared with Viewers. Add Members to the workspace instead.",
                       {"user_id": "Pick a Viewer."})
    if viewer.disabled_at is not None or viewer.activated_at is None:
        reason = "is disabled" if viewer.disabled_at else "hasn't accepted their invite yet"
        raise AppError(422, "NOT_ACTIVE_VIEWER", f"{viewer.full_name} {reason}, so nothing can be shared with them.",
                       {"user_id": f"{viewer.full_name} {reason}."})

    now = datetime.now(timezone.utc)
    expires_at = body.expires_at or now + timedelta(days=DEFAULT_DAYS)
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        raise AppError(422, "BAD_END_DATE", "The end date must be in the future.", {"expires_at": "Pick a future date."})

    stmt = pg_insert(LinkShare).values(link_id=link.id, user_id=viewer.id, company_id=user.company_id,
                                       shared_by_id=user.id, expires_at=expires_at)
    # Sharing again just moves the end date.
    await db.execute(stmt.on_conflict_do_update(
        index_elements=[LinkShare.link_id, LinkShare.user_id],
        set_={"expires_at": stmt.excluded.expires_at, "shared_by_id": stmt.excluded.shared_by_id},
    ))
    await db.commit()
    return ShareOut(user_id=viewer.id, full_name=viewer.full_name, email=viewer.email,
                    shared_by=user.full_name, expires_at=expires_at)


@router.delete("/links/{link_id}/shares/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unshare_link(link_id: int, user_id: int, user: CurrentUser, db: DB):
    link = await find_link(db, user, link_id, for_edit=True)
    await db.execute(delete(LinkShare).where(LinkShare.link_id == link.id, LinkShare.user_id == user_id))
    await db.commit()


@router.get("/shared-with-me", response_model=list[SharedLinkOut])
async def shared_with_me(user: CurrentUser, db: DB):
    sharer = aliased(User)
    rows = (await db.execute(
        select(LinkShare, Link, sharer.full_name)
        .join(Link, Link.id == LinkShare.link_id)
        .outerjoin(sharer, sharer.id == LinkShare.shared_by_id)
        .where(LinkShare.user_id == user.id, LinkShare.expires_at > func.now(), Link.deleted_at.is_(None))
        .order_by(LinkShare.expires_at)
    )).all()
    links = await to_out(db, [link for _, link, _ in rows], user)
    return [SharedLinkOut(link=lo, shared_by=by, expires_at=s.expires_at) for lo, (s, _, by) in zip(links, rows)]
