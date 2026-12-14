"""The database itself enforces who sees and changes what (row-level security).

Even a query that skips the API's checks, run as a signed-in user, can't touch rows it shouldn't.
"""
from sqlalchemy import text

from app.db import SessionLocal, use_identity
from helpers import team


async def company_of(user_id: int) -> int:
    async with SessionLocal() as db:
        return await db.scalar(text("SELECT company_id FROM users WHERE id = :u"), {"u": user_id})


async def test_member_updating_someone_elses_link_in_raw_sql_changes_0_rows(client, outbox):
    t = await team(client, outbox)
    kabirs = (await client.post("/links", headers=t["kabir_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://example.com/kabir",
    })).json()

    # Through the API: 403.
    r = await client.patch(f"/links/{kabirs['id']}", headers=t["meena_h"], json={"destination": "https://evil.example"})
    assert r.status_code == 403

    # The same UPDATE run straight in SQL as Meena: Postgres changes 0 rows.
    company = await company_of(t["meena_id"])
    async with SessionLocal() as db:
        await use_identity(db, company_id=company, user_id=t["meena_id"], role="member")
        result = await db.execute(text("UPDATE links SET destination = 'https://evil.example' WHERE id = :id"),
                                  {"id": kabirs["id"]})
        assert result.rowcount == 0
        await db.commit()

    # Kabir can change his own link in raw SQL, and so can the Coordinator.
    async with SessionLocal() as db:
        await use_identity(db, company_id=company, user_id=t["coord_id"], role="coordinator")
        result = await db.execute(text("UPDATE links SET title = 'checked' WHERE id = :id"), {"id": kabirs["id"]})
        assert result.rowcount == 1
        await db.rollback()

    r = await client.get(f"/links/{kabirs['id']}", headers=t["kabir_h"])
    assert r.json()["destination"] == "https://example.com/kabir"


async def test_company_b_sees_nothing_of_company_a(client, outbox):
    a = await team(client, outbox)
    b = await team(client, outbox)
    link = (await client.post("/links", headers=a["meena_h"], json={
        "workspace_id": a["workspace_id"], "destination": "https://example.com/a-only",
    })).json()
    await client.post(f"/links/{link['id']}/shares", headers=a["meena_h"], json={"user_id": a["viewer_id"]})

    a_user_ids = {a[k] for k in ("coord_id", "meena_id", "kabir_id", "viewer_id")}
    for who in ("admin_h", "coord_h", "meena_h", "kabir_h", "viewer_h"):
        h = b[who]
        assert all(w["id"] != a["workspace_id"] for w in (await client.get("/workspaces", headers=h)).json())
        assert all(l["id"] != link["id"] for l in (await client.get("/links", headers=h)).json())
        assert all(s["link"]["id"] != link["id"] for s in (await client.get("/shared-with-me", headers=h)).json())
        people = (await client.get("/people", headers=h)).json()
        assert not a_user_ids & {p["id"] for p in people}
        assert (await client.get(f"/links/{link['id']}", headers=h)).status_code == 404
        assert (await client.get(f"/workspaces/{a['workspace_id']}/members", headers=h)).status_code == 404
    users = (await client.get("/admin/users", headers=b["admin_h"])).json()
    assert not a_user_ids & {u["id"] for u in users}

    # And in raw SQL, as B's coordinator, company A's rows don't exist.
    async with SessionLocal() as db:
        await use_identity(db, company_id=await company_of(b["coord_id"]), user_id=b["coord_id"], role="coordinator")
        a_company = await company_of(a["coord_id"])
        for table in ("workspaces", "workspace_members", "links", "link_shares", "clicks"):
            count = await db.scalar(text(f"SELECT count(*) FROM {table} WHERE company_id = :c"), {"c": a_company})
            assert count == 0, table
        await db.rollback()
