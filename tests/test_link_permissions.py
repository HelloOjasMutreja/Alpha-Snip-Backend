import uuid

from helpers import team


async def make_link(client, headers, workspace_id, **extra):
    r = await client.post("/links", headers=headers, json={
        "workspace_id": workspace_id, "destination": "https://example.com/a", **extra,
    })
    assert r.status_code == 201, r.text
    return r.json()


async def test_member_cannot_edit_or_delete_someone_elses_link(client, outbox):
    t = await team(client, outbox)
    kabirs = await make_link(client, t["kabir_h"], t["workspace_id"])

    r = await client.get(f"/links/{kabirs['id']}", headers=t["meena_h"])       # Meena can see it...
    assert r.status_code == 200 and r.json()["can_edit"] is False
    r = await client.patch(f"/links/{kabirs['id']}", headers=t["meena_h"], json={"title": "mine now"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "NOT_YOUR_LINK"   # ...but not change it
    assert (await client.delete(f"/links/{kabirs['id']}", headers=t["meena_h"])).status_code == 403

    r = await client.patch(f"/links/{kabirs['id']}", headers=t["coord_h"], json={"title": "fixed by coordinator"})
    assert r.status_code == 200                                                 # coordinators can edit any


async def test_viewer_cannot_create_links_and_outsiders_see_nothing(client, outbox):
    t = await team(client, outbox)
    r = await client.post("/links", headers=t["viewer_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://example.com",
    })
    assert r.status_code == 403
    link = await make_link(client, t["meena_h"], t["workspace_id"])
    # The viewer isn't in the workspace and nothing was shared: the link doesn't exist for them.
    assert (await client.get(f"/links/{link['id']}", headers=t["viewer_h"])).status_code == 404


async def test_short_aliases_are_for_coordinators_and_auto_codes_are_7_chars(client, outbox):
    t = await team(client, outbox)
    r = await client.post("/links", headers=t["meena_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://example.com", "alias": "ab",
    })
    assert r.status_code == 403 and r.json()["error"]["code"] == "ALIAS_TOO_SHORT"
    link = await make_link(client, t["meena_h"], t["workspace_id"])
    assert len(link["code"]) == 7 and link["code"].isalnum()


async def test_reserved_and_taken_aliases_are_refused(client, outbox):
    t = await team(client, outbox)
    r = await client.post("/links", headers=t["meena_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://example.com", "alias": "admin",
    })
    assert r.status_code == 422 and "alias" in r.json()["error"]["fields"]
    taken = f"taken-{uuid.uuid4().hex[:6]}"
    await make_link(client, t["meena_h"], t["workspace_id"], alias=taken)
    r = await client.post("/links", headers=t["kabir_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://example.com", "alias": taken,
    })
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALIAS_TAKEN"


async def test_workspaces_only_take_active_colleagues(client, outbox):
    t = await team(client, outbox)
    r = await client.post("/admin/users", headers=t["admin_h"], json={
        "email": f"new@{t['admin']['email_domain']}", "full_name": "Not Joined", "role": "member",
    })
    pending_id = r.json()["id"]
    r = await client.post(f"/workspaces/{t['workspace_id']}/members", headers=t["coord_h"], json={"user_id": pending_id})
    assert r.status_code == 422 and r.json()["error"]["code"] == "MEMBER_NOT_ACTIVE"
    r = await client.get("/workspaces", headers=t["meena_h"])
    assert [w["name"] for w in r.json()] == ["Diwali campaign"] and r.json()[0]["my_role"] == "member"
