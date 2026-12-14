"""Workspaces: a company has many, each has members and links.

Coordinators create and archive workspaces and manage the people in the ones they belong to.
Everyone else sees only the workspaces they are a member of.
"""
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.db import DB
from app.deps import CurrentUser, require_role
from app.errors import AppError
from app.models import Link, User, Workspace, WorkspaceMember
from app.schemas import MemberIn, PersonOut, WorkspaceIn, WorkspaceOut

router = APIRouter(tags=["workspaces"])

Coordinator = Annotated[User, require_role("coordinator")]


def person_status(u: User) -> str:
    if u.disabled_at:
        return "disabled"
    return "active" if u.activated_at else "invited"


async def is_member(db: DB, workspace_id: int, user_id: int) -> bool:
    return bool(await db.scalar(select(func.count()).select_from(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id)))


async def my_workspace(db: DB, user: User, workspace_id: int) -> Workspace:
    """A workspace in the user's company that they belong to, or 404."""
    ws = await db.scalar(select(Workspace).where(Workspace.id == workspace_id, Workspace.company_id == user.company_id))
    if ws is None or not await is_member(db, ws.id, user.id):
        raise AppError(404, "WORKSPACE_NOT_FOUND", "No such workspace, or you're not a member of it.")
    return ws


async def active_colleagues(db: DB, user: User, ids: list[int]) -> list[User]:
    """Only active users of the same company can be added to a workspace."""
    if not ids:
        return []
    found = (await db.scalars(select(User).where(
        User.id.in_(ids), User.company_id == user.company_id,
        User.activated_at.is_not(None), User.disabled_at.is_(None),
    ))).all()
    if len(found) != len(set(ids)):
        raise AppError(422, "MEMBER_NOT_ACTIVE", "Only active people from your company can be added.",
                       {"member_ids": "Someone in this list hasn't joined yet, is disabled, or isn't in your company."})
    return list(found)


async def to_out(db: DB, ws: Workspace, me: User) -> WorkspaceOut:
    links = await db.scalar(select(func.count()).select_from(Link).where(
        Link.workspace_id == ws.id, Link.deleted_at.is_(None)))
    members = await db.scalar(select(func.count()).select_from(WorkspaceMember).where(
        WorkspaceMember.workspace_id == ws.id))
    return WorkspaceOut(id=ws.id, name=ws.name, description=ws.description, archived_at=ws.archived_at,
                        link_count=links, member_count=members, my_role=me.role.name, created_at=ws.created_at)


@router.get("/people", response_model=list[PersonOut])
async def list_people(user: CurrentUser, db: DB):
    """Everyone in your company, for member and share pickers."""
    people = await db.scalars(select(User).where(User.company_id == user.company_id).order_by(User.full_name))
    return [PersonOut(id=u.id, full_name=u.full_name, email=u.email, role=u.role.name, status=person_status(u))
            for u in people]


@router.get("/workspaces", response_model=list[WorkspaceOut])
async def list_workspaces(user: CurrentUser, db: DB):
    workspaces = await db.scalars(
        select(Workspace)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id, Workspace.archived_at.is_(None))
        .order_by(Workspace.name)
    )
    return [await to_out(db, ws, user) for ws in workspaces]


@router.post("/workspaces", status_code=status.HTTP_201_CREATED, response_model=WorkspaceOut)
async def create_workspace(body: WorkspaceIn, user: Coordinator, db: DB):
    people = await active_colleagues(db, user, [i for i in body.member_ids if i != user.id])
    ws = Workspace(company_id=user.company_id, name=body.name.strip(), description=body.description.strip(),
                   created_by_id=user.id)
    db.add(ws)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise AppError(409, "WORKSPACE_EXISTS", "There's already a workspace with that name.",
                       {"name": "Pick another name."})
    for p in [user, *people]:  # the coordinator who creates it is always a member
        db.add(WorkspaceMember(workspace_id=ws.id, user_id=p.id, company_id=user.company_id, added_by_id=user.id))
    await db.commit()
    await db.refresh(ws)
    return await to_out(db, ws, user)


@router.get("/workspaces/{workspace_id}/members", response_model=list[PersonOut])
async def list_members(workspace_id: int, user: CurrentUser, db: DB):
    ws = await my_workspace(db, user, workspace_id)
    people = await db.scalars(select(User).join(WorkspaceMember, WorkspaceMember.user_id == User.id)
                              .where(WorkspaceMember.workspace_id == ws.id).order_by(User.full_name))
    return [PersonOut(id=u.id, full_name=u.full_name, email=u.email, role=u.role.name, status=person_status(u))
            for u in people]


@router.post("/workspaces/{workspace_id}/members", status_code=status.HTTP_204_NO_CONTENT)
async def add_member(workspace_id: int, body: MemberIn, user: Coordinator, db: DB):
    ws = await my_workspace(db, user, workspace_id)
    [person] = await active_colleagues(db, user, [body.user_id])
    if not await is_member(db, ws.id, person.id):
        db.add(WorkspaceMember(workspace_id=ws.id, user_id=person.id, company_id=user.company_id,
                               added_by_id=user.id))
        await db.commit()


@router.delete("/workspaces/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(workspace_id: int, user_id: int, user: Coordinator, db: DB):
    ws = await my_workspace(db, user, workspace_id)
    if user_id == user.id:
        raise AppError(400, "CANNOT_REMOVE_SELF", "You can't remove yourself from a workspace.")
    await db.execute(delete(WorkspaceMember).where(WorkspaceMember.workspace_id == ws.id,
                                                   WorkspaceMember.user_id == user_id))
    await db.commit()


@router.post("/workspaces/{workspace_id}/archive", response_model=WorkspaceOut)
async def archive_workspace(workspace_id: int, user: Coordinator, db: DB):
    ws = await my_workspace(db, user, workspace_id)
    ws.archived_at = ws.archived_at or datetime.now(timezone.utc)
    await db.commit()
    return await to_out(db, ws, user)
