import re
import uuid

PASSWORD = "Blue-Kettle-Rain-42!"


def new_domain() -> str:
    return f"t{uuid.uuid4().hex[:12]}.snip-test.com"  # unique every run; cleaned up afterwards


async def signup(client, domain: str | None = None, name: str = "Asha Rao", local: str = "asha"):
    domain = domain or new_domain()
    return await client.post("/auth/signup", json={
        "full_name": name, "email": f"{local}@{domain}", "company_name": f"Co {domain}",
        "password": PASSWORD, "accept_terms": True,
    })


def last_code(outbox) -> str:
    return re.search(r"\b(\d{6})\b", outbox[-1]["text"]).group(1)


async def sign_in(client, outbox, email: str, password: str = PASSWORD) -> dict:
    r = await client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    r = await client.post("/auth/login/verify", json={"challenge": r.json()["challenge"], "code": last_code(outbox)})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def last_invite_token(outbox) -> str:
    return re.search(r"/invite/([A-Za-z0-9_-]+)", outbox[-1]["text"]).group(1)


async def admin_with_member(client, outbox, *, role: str = "member", name: str = "Meena Iyer", local: str = "meena"):
    """A fresh company whose admin has invited one person. Returns (admin_headers, admin_json, invited_user_json)."""
    admin = (await signup(client)).json()
    headers = await sign_in(client, outbox, admin["admin_email"])
    r = await client.post("/admin/users", headers=headers, json={
        "email": f"{local}@{admin['email_domain']}", "full_name": name, "role": role,
    })
    assert r.status_code == 201, r.text
    return headers, admin, r.json()
