from sqlalchemy import text

from app.db import engine
from helpers import PASSWORD, last_invite_token, team


async def test_share_needs_an_active_viewer_and_ends_on_its_end_date(client, outbox):
    t = await team(client, outbox)
    link = (await client.post("/links", headers=t["meena_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://in.pinterest.com/rangoli",
    })).json()

    # A Viewer who was invited but hasn't accepted yet.
    r = await client.post("/admin/users", headers=t["admin_h"], json={
        "email": f"tara@{t['admin']['email_domain']}", "full_name": "Tara Menon", "role": "viewer",
    })
    tara_id, tara_link = r.json()["id"], last_invite_token(outbox)

    r = await client.post(f"/links/{link['id']}/shares", headers=t["meena_h"], json={"user_id": tara_id})
    assert r.status_code == 422 and r.json()["error"]["code"] == "NOT_ACTIVE_VIEWER"

    # After she accepts, the same share works and she can open the link.
    r = await client.post(f"/invites/{tara_link}/accept", json={"password": PASSWORD})
    tara_h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = await client.post(f"/links/{link['id']}/shares", headers=t["meena_h"], json={"user_id": tara_id})
    assert r.status_code == 201
    assert (await client.get(f"/links/{link['id']}", headers=tara_h)).status_code == 200
    assert [s["link"]["id"] for s in (await client.get("/shared-with-me", headers=tara_h)).json()] == [link["id"]]

    # Move the end date into the past (as if 30 days went by): the link is gone for her.
    async with engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.system', 'on', true)"))
        await conn.execute(text("UPDATE link_shares SET expires_at = now() - interval '1 minute' "
                                "WHERE link_id = :l AND user_id = :u"), {"l": link["id"], "u": tara_id})
    assert (await client.get(f"/links/{link['id']}", headers=tara_h)).status_code == 404
    assert (await client.get("/shared-with-me", headers=tara_h)).json() == []


async def test_only_viewers_can_get_single_link_shares_and_only_editors_can_share(client, outbox):
    t = await team(client, outbox)
    kabirs = (await client.post("/links", headers=t["kabir_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://example.com/k",
    })).json()
    r = await client.post(f"/links/{kabirs['id']}/shares", headers=t["kabir_h"], json={"user_id": t["meena_id"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "NOT_A_VIEWER"
    r = await client.post(f"/links/{kabirs['id']}/shares", headers=t["meena_h"], json={"user_id": t["viewer_id"]})
    assert r.status_code == 403                                     # Meena can't share Kabir's link
    r = await client.post(f"/links/{kabirs['id']}/shares", headers=t["coord_h"], json={"user_id": t["viewer_id"]})
    assert r.status_code == 201                                     # the Coordinator can


async def test_shared_viewer_can_read_but_not_edit(client, outbox):
    t = await team(client, outbox)
    link = (await client.post("/links", headers=t["meena_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://example.com/m",
    })).json()
    await client.post(f"/links/{link['id']}/shares", headers=t["meena_h"], json={"user_id": t["viewer_id"]})
    r = await client.get(f"/links/{link['id']}", headers=t["viewer_h"])
    assert r.status_code == 200 and r.json()["can_edit"] is False
    r = await client.patch(f"/links/{link['id']}", headers=t["viewer_h"], json={"title": "nope"})
    assert r.status_code == 403
