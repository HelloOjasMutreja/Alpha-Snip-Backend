from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import DB
from app.models import Company, Role, User
from app.schemas import WorkspaceCreate, WorkspaceOut
from app.security import hash_password
from app.errors import AppError

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.post("", status_code=status.HTTP_201_CREATED, response_model=WorkspaceOut)
async def create_workspace(body: WorkspaceCreate, db: DB):
    admin_role = await db.scalar(select(Role).where(Role.name == "admin"))
    if admin_role is None:
        raise RuntimeError("roles table is empty: run the migrations")

    company = Company(name=body.workspace_name.strip(), email_domain=body.email_domain)
    admin = User(
        company=company,
        role=admin_role,
        full_name=body.full_name.strip(),
        email=body.email,
        password_hash=await hash_password(body.password),
    )
    db.add_all([company, admin])
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise AppError(
            409,
            "WORKSPACE_EXISTS",
            "A workspace already uses this name or email domain, or this email is registered.",
        )

    await db.refresh(admin)  # load the values Postgres filled in (server defaults)
    return WorkspaceOut(
        company_id=company.id,
        company_name=company.name,
        email_domain=company.email_domain,
        admin_id=admin.id,
        admin_email=admin.email,
        admin_status=admin.status,
    )