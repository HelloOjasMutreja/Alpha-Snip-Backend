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


async def join(client, outbox, admin_headers, admin, *, role: str, name: str, local: str):
    """Admin invites someone, they accept. Returns (their headers, their user id)."""
    r = await client.post("/admin/users", headers=admin_headers, json={
        "email": f"{local}@{admin['email_domain']}", "full_name": name, "role": role,
    })
    assert r.status_code == 201, r.text
    user_id = r.json()["id"]
    r = await client.post(f"/invites/{last_invite_token(outbox)}/accept", json={"password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, user_id


async def team(client, outbox):
    """A company with a coordinator, two members and a viewer, and a workspace holding all but the viewer."""
    admin = (await signup(client)).json()
    admin_h = await sign_in(client, outbox, admin["admin_email"])
    coord_h, coord_id = await join(client, outbox, admin_h, admin, role="coordinator", name="Vikram Shah", local="vikram")
    meena_h, meena_id = await join(client, outbox, admin_h, admin, role="member", name="Meena Iyer", local="meena")
    kabir_h, kabir_id = await join(client, outbox, admin_h, admin, role="member", name="Kabir Das", local="kabir")
    viewer_h, viewer_id = await join(client, outbox, admin_h, admin, role="viewer", name="Ravi Kumar", local="ravi")
    r = await client.post("/workspaces", headers=coord_h, json={
        "name": "Diwali campaign", "member_ids": [meena_id, kabir_id],
    })
    assert r.status_code == 201, r.text
    return {
        "admin": admin, "admin_h": admin_h, "coord_h": coord_h, "coord_id": coord_id,
        "meena_h": meena_h, "meena_id": meena_id, "kabir_h": kabir_h, "kabir_id": kabir_id,
        "viewer_h": viewer_h, "viewer_id": viewer_id, "workspace_id": r.json()["id"],
    }
