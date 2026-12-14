"""Links: create, list, edit, move to Trash, restore.

Who can see a link: members of its workspace, or a Viewer it was shared with (until the share ends).
Who can change it: a Coordinator who is a member of its workspace, or the Member who owns it.
"""
import secrets
import string
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.db import DB
from app.deps import CurrentUser, require_role
from app.errors import AppError
from app.models import Click, Link, LinkShare, User, WorkspaceMember
from app.routers.workspaces import my_workspace
from app.schemas import LinkIn, LinkOut, LinkPatch

router = APIRouter(prefix="/links", tags=["links"])

Creator = Annotated[User, require_role("coordinator", "member")]

BASE62 = string.ascii_letters + string.digits
TRASH_DAYS = 30


def visible_to(user: User) -> ColumnElement[bool]:
    """SQL condition: links this user may see."""
    my_workspaces = select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id)
    shared_with_me = select(LinkShare.link_id).where(LinkShare.user_id == user.id, LinkShare.expires_at > func.now())
    return and_(Link.company_id == user.company_id,
                or_(Link.workspace_id.in_(my_workspaces), Link.id.in_(shared_with_me)))


async def my_workspace_ids(db: DB, user: User) -> set[int]:
    return set(await db.scalars(select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user.id)))


def can_edit(user: User, link: Link, workspace_ids: set[int]) -> bool:
    if link.workspace_id not in workspace_ids:
        return False  # e.g. a Viewer who only has a share
    return user.role.name == "coordinator" or (user.role.name == "member" and link.owner_id == user.id)


async def to_out(db: DB, links: list[Link], user: User) -> list[LinkOut]:
    ids = [link.id for link in links]
    counts = dict((await db.execute(
        select(Click.link_id, func.count()).where(Click.link_id.in_(ids)).group_by(Click.link_id)
    )).all()) if ids else {}
    ws_ids = await my_workspace_ids(db, user)
    return [LinkOut(
        id=link.id, code=link.code, short_url=f"{settings.short_url_base}/{link.code}",
        destination=link.destination, title=link.title, tags=link.tags,
        workspace_id=link.workspace_id, workspace_name=link.workspace.name,
        owner_id=link.owner_id, owner_name=link.owner.full_name, clicks=counts.get(link.id, 0),
        can_edit=can_edit(user, link, ws_ids), created_at=link.created_at, updated_at=link.updated_at,
        deleted_at=link.deleted_at,
    ) for link in links]


async def find_link(db: DB, user: User, link_id: int, *, for_edit: bool, in_trash: bool = False) -> Link:
    link = await db.scalar(select(Link).where(Link.id == link_id, visible_to(user)))
    if link is None or (link.deleted_at is not None) != in_trash:
        raise AppError(404, "LINK_NOT_FOUND", "No such link, or you don't have access to it.")
    if for_edit and not can_edit(user, link, await my_workspace_ids(db, user)):
        raise AppError(403, "NOT_YOUR_LINK", "You can only change links you created.")
    return link


@router.get("", response_model=list[LinkOut])
async def list_links(
    user: CurrentUser, db: DB,
    workspace_id: int | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    tag: str | None = None,
    mine: bool = False,
    trash: bool = False,
    sort: Annotated[str, Query(pattern="^(created|clicks)$")] = "created",
):
    query = select(Link).where(visible_to(user))
    if trash:
        query = query.where(Link.deleted_at > datetime.now(timezone.utc) - timedelta(days=TRASH_DAYS))
    else:
        query = query.where(Link.deleted_at.is_(None))
    if workspace_id:
        query = query.where(Link.workspace_id == workspace_id)
    if q:
        like = f"%{q}%"
        query = query.where(or_(Link.code.ilike(like), Link.title.ilike(like), Link.destination.ilike(like)))
    if tag:
        query = query.where(Link.tags.any(tag.lower()))
    if mine:
        query = query.where(Link.owner_id == user.id)
    links = list(await db.scalars(query.order_by(Link.created_at.desc())))
    out = await to_out(db, links, user)
    if sort == "clicks":
        out.sort(key=lambda link: link.clicks, reverse=True)
    return out


@router.post("", status_code=status.HTTP_201_CREATED, response_model=LinkOut)
async def create_link(body: LinkIn, user: Creator, db: DB):
    ws = await my_workspace(db, user, body.workspace_id)
    if ws.archived_at:
        raise AppError(409, "WORKSPACE_ARCHIVED", "This workspace is archived.")

    if body.alias:
        if len(body.alias) <= 3 and user.role.name != "coordinator":
            raise AppError(403, "ALIAS_TOO_SHORT", "Aliases of 3 characters or fewer are for Coordinators.",
                           {"alias": "Use at least 4 characters."})
        if await db.scalar(select(Link.id).where(Link.code == body.alias)):
            raise AppError(409, "ALIAS_TAKEN", "That alias is taken.", {"alias": "Someone already uses this alias."})
        code = body.alias
    else:
        code = ""
        for _ in range(5):  # 62^7 ≈ 3.5 trillion codes: a clash is rare, but check anyway
            code = "".join(secrets.choice(BASE62) for _ in range(7))
            if not await db.scalar(select(Link.id).where(Link.code == code)):
                break

    link = Link(company_id=user.company_id, workspace_id=ws.id, owner_id=user.id, code=code,
                destination=body.destination, title=body.title.strip(), tags=body.tags)
    db.add(link)
    try:
        await db.commit()
    except IntegrityError:  # two people grabbed the same alias at the same moment
        await db.rollback()
        raise AppError(409, "ALIAS_TAKEN", "That alias is taken.", {"alias": "Someone already uses this alias."})
    await db.refresh(link)
    return (await to_out(db, [link], user))[0]


@router.get("/{link_id}", response_model=LinkOut)
async def get_link(link_id: int, user: CurrentUser, db: DB):
    link = await find_link(db, user, link_id, for_edit=False)
    return (await to_out(db, [link], user))[0]


@router.patch("/{link_id}", response_model=LinkOut)
async def update_link(link_id: int, body: LinkPatch, user: CurrentUser, db: DB):
    """The code never changes; the very next redirect uses the new destination."""
    link = await find_link(db, user, link_id, for_edit=True)
    if body.destination is not None:
        link.destination = body.destination
    if body.title is not None:
        link.title = body.title.strip()
    if body.tags is not None:
        link.tags = body.tags
    await db.commit()
    await db.refresh(link)
    return (await to_out(db, [link], user))[0]


@router.delete("/{link_id}", response_model=LinkOut)
async def trash_link(link_id: int, user: CurrentUser, db: DB):
    """Moves the link to Trash: it stops redirecting at once (410)."""
    link = await find_link(db, user, link_id, for_edit=True)
    link.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(link)  # updated_at was set by Postgres (onupdate): load it before reading
    return (await to_out(db, [link], user))[0]


@router.post("/{link_id}/restore", response_model=LinkOut)
async def restore_link(link_id: int, user: CurrentUser, db: DB):
    link = await find_link(db, user, link_id, for_edit=True, in_trash=True)
    if link.deleted_at < datetime.now(timezone.utc) - timedelta(days=TRASH_DAYS):
        raise AppError(410, "TRASH_EXPIRED", "This link was in Trash for more than 30 days and can't be restored.")
    link.deleted_at = None
    await db.commit()
    await db.refresh(link)
    return (await to_out(db, [link], user))[0]
