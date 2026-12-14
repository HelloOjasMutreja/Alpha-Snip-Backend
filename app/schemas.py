import re
import uuid
from urllib.parse import urlparse
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from datetime import datetime
from typing import Literal

PERSONAL_DOMAINS = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "proton.me"}


def password_problems(password: str, *, name: str, email: str) -> list[str]:
    problems = []
    if len(password) < 12:
        problems.append("at least 12 characters")
    if not (re.search(r"[a-z]", password) and re.search(r"[A-Z]", password)):
        problems.append("upper and lower case letters")
    if not re.search(r"\d", password):
        problems.append("a number")
    if not re.search(r"[^A-Za-z0-9]", password):
        problems.append("a symbol")
    pw = password.lower()
    personal = [p for p in name.lower().split() if len(p) >= 3] + [email.split("@")[0]]
    if any(p in pw for p in personal):
        problems.append("no part of your name or email")
    return problems


class SignupIn(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    company_name: str = Field(min_length=2, max_length=120)
    password: str = Field(max_length=128)
    accept_terms: bool

    @field_validator("email")
    @classmethod
    def work_email_only(cls, v: str) -> str:
        v = v.strip().lower()
        if v.split("@")[1] in PERSONAL_DOMAINS:
            raise ValueError("use your work email; personal domains are not allowed")
        return v

    @model_validator(mode="after")
    def check_terms_and_password(self):
        if not self.accept_terms:
            raise ValueError("you must accept the Terms of Service")
        problems = password_problems(self.password, name=self.full_name, email=self.email)
        if problems:
            raise ValueError("password needs: " + ", ".join(problems))
        return self

    @property
    def email_domain(self) -> str:
        return self.email.split("@")[1]


class SignupOut(BaseModel):
    tenant_id: uuid.UUID
    company_name: str
    email_domain: str
    admin_id: int
    admin_email: str
    admin_status: str


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds

RoleName = Literal["admin", "coordinator", "member", "viewer"]


class MeOut(BaseModel):
    id: int
    full_name: str
    email: str
    role: str
    status: str
    workspace: str          # company name
    tenant_id: uuid.UUID
    last_login_at: datetime | None


class UserRow(BaseModel):
    id: int
    full_name: str
    email: str
    role: str
    status: str             # active / invite_sent / invite_expired / invite_revoked / disabled
    last_login_at: datetime | None
    created_at: datetime


class UserPatch(BaseModel):
    status: Literal["active", "disabled"] | None = None
    role: RoleName | None = None
    reason: str | None = Field(default=None, max_length=500)

class LoginChallengeOut(BaseModel):
    challenge: str
    sent_to: str      # masked, e.g. p•••@gmail.com
    expires_in: int   # seconds until the code expires
    resend_in: int    # seconds until another code may be requested


class ChallengeIn(BaseModel):
    challenge: str = Field(max_length=1000)


class VerifyIn(ChallengeIn):
    code: str = Field(pattern=r"^\d{6}$")


class InviteIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=100)
    role: Literal["coordinator", "member", "viewer"]
    expires_hours: Literal[24, 48, 168] = 48      # 24 h, 48 h or 7 days
    note: str | None = Field(default=None, max_length=500)

    @field_validator("email")
    @classmethod
    def lower_email(cls, v: str) -> str:
        return v.strip().lower()


class InviteInfo(BaseModel):
    """What the set-password page shows before the person picks a password."""
    email: str
    full_name: str
    company_name: str
    role: str
    invited_by: str | None
    expires_at: datetime


class AcceptIn(BaseModel):
    password: str = Field(max_length=128)


# ---- workspaces, people, links ----

class PersonOut(BaseModel):
    id: int
    full_name: str
    email: str
    role: str
    status: str  # active / invited / disabled


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=500)
    member_ids: list[int] = Field(default_factory=list, max_length=200)


class WorkspaceOut(BaseModel):
    id: int
    name: str
    description: str
    archived_at: datetime | None
    link_count: int
    member_count: int
    my_role: str          # your company role, shown as a badge
    created_at: datetime


class MemberIn(BaseModel):
    user_id: int


ALIAS_RE = re.compile(r"^[A-Za-z0-9-]{1,40}$")
RESERVED_ALIASES = {
    "admin", "api", "app", "auth", "login", "logout", "signup", "invite", "invites", "links", "workspaces",
    "people", "health", "docs", "redoc", "openapi", "static", "assets", "home", "settings", "help", "about",
    "me", "trash", "www", "mail", "support", "shared",
}


def check_destination(v: str) -> str:
    v = v.strip()
    parts = urlparse(v)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("enter a full web address starting with http:// or https://")
    return v


class LinkIn(BaseModel):
    workspace_id: int
    destination: str = Field(max_length=2048)
    alias: str | None = Field(default=None, max_length=40)
    title: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("destination")
    @classmethod
    def check_dest(cls, v: str) -> str:
        return check_destination(v)

    @field_validator("alias")
    @classmethod
    def check_alias(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip()
        if not ALIAS_RE.match(v):
            raise ValueError("use letters, numbers and hyphens only")
        if v.lower() in RESERVED_ALIASES:
            raise ValueError(f"'{v}' is reserved; pick another")
        return v

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, v: list[str]) -> list[str]:
        return sorted({t.strip().lower()[:40] for t in v if t.strip()})


class LinkPatch(BaseModel):
    destination: str | None = Field(default=None, max_length=2048)
    title: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = Field(default=None, max_length=10)

    @field_validator("destination")
    @classmethod
    def check_dest(cls, v: str | None) -> str | None:
        return None if v is None else check_destination(v)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, v: list[str] | None) -> list[str] | None:
        return None if v is None else sorted({t.strip().lower()[:40] for t in v if t.strip()})


class LinkOut(BaseModel):
    id: int
    code: str
    short_url: str
    destination: str
    title: str
    tags: list[str]
    workspace_id: int
    workspace_name: str
    owner_id: int
    owner_name: str
    clicks: int
    can_edit: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


# ---- sharing one link with a Viewer ----

class ShareIn(BaseModel):
    user_id: int
    expires_at: datetime | None = None   # default: 30 days from now


class ShareOut(BaseModel):
    user_id: int
    full_name: str
    email: str
    shared_by: str | None
    expires_at: datetime


class SharedLinkOut(BaseModel):
    link: LinkOut
    shared_by: str | None
    expires_at: datetime
