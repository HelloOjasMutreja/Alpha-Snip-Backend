import re
import uuid
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from datetime import datetime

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


class WorkspaceCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=100)
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9._-]+$")
    email: EmailStr
    workspace_name: str = Field(min_length=2, max_length=120)
    password: str = Field(max_length=128)
    accept_terms: bool

    @field_validator("username")
    @classmethod
    def lower_username(cls, v: str) -> str:
        return v.lower()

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


class WorkspaceOut(BaseModel):
    tenant_id: uuid.UUID
    company_name: str
    email_domain: str
    admin_id: int
    admin_username: str
    admin_email: str
    admin_status: str


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds


class MeOut(BaseModel):
    id: int
    username: str
    full_name: str
    company_email: str | None
    personal_email: str
    role: str
    status: str
    workspace: str
    tenant_id: uuid.UUID
    last_login_at: datetime | None

class LoginChallengeOut(BaseModel):
    challenge: str
    sent_to: str      # masked, e.g. p•••@gmail.com
    expires_in: int   # seconds until the code expires
    resend_in: int    # seconds until another code may be requested


class ChallengeIn(BaseModel):
    challenge: str = Field(max_length=1000)


class VerifyIn(ChallengeIn):
    code: str = Field(pattern=r"^\d{6}$")