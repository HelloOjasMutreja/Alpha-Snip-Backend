import uuid

from helpers import team


def alias() -> str:
    return f"diwali-{uuid.uuid4().hex[:8]}"   # codes are global, so tests use unique ones


async def test_redirect_follows_the_latest_destination(client, outbox):
    t = await team(client, outbox)
    code = alias()
    r = await client.post("/links", headers=t["meena_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://open.spotify.com/playlist/one", "alias": code,
    })
    assert r.status_code == 201, r.text
    link = r.json()

    r = await client.get(f"/{code}")                               # httpx doesn't follow redirects by default
    assert r.status_code == 302
    assert r.headers["location"] == "https://open.spotify.com/playlist/one"
    assert r.headers["cache-control"] == "private, max-age=90"

    r = await client.patch(f"/links/{link['id']}", headers=t["meena_h"],
                           json={"destination": "https://open.spotify.com/playlist/two"})
    assert r.status_code == 200 and r.json()["code"] == code       # the code never changes

    r = await client.get(f"/{code}")
    assert r.status_code == 302
    assert r.headers["location"] == "https://open.spotify.com/playlist/two"


async def test_unknown_code_is_404_and_trashed_link_is_410_until_restored(client, outbox):
    t = await team(client, outbox)
    assert (await client.get(f"/{alias()}")).status_code == 404

    code = alias()
    link = (await client.post("/links", headers=t["meena_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://example.com/page", "alias": code,
    })).json()
    assert (await client.delete(f"/links/{link['id']}", headers=t["meena_h"])).status_code == 200
    assert (await client.get(f"/{code}")).status_code == 410

    assert (await client.post(f"/links/{link['id']}/restore", headers=t["meena_h"])).status_code == 200
    assert (await client.get(f"/{code}")).status_code == 302


async def test_clicks_are_counted_but_bots_and_head_requests_are_not(client, outbox):
    t = await team(client, outbox)
    code = alias()
    link = (await client.post("/links", headers=t["meena_h"], json={
        "workspace_id": t["workspace_id"], "destination": "https://example.com/x", "alias": code,
    })).json()
    await client.get(f"/{code}", headers={"user-agent": "Mozilla/5.0 (iPhone)"})
    await client.get(f"/{code}", headers={"user-agent": "WhatsApp/2.23"})
    await client.head(f"/{code}")
    r = await client.get(f"/links/{link['id']}", headers=t["meena_h"])
    assert r.json()["clicks"] == 1


async def test_destination_must_be_http_or_https(client, outbox):
    t = await team(client, outbox)
    r = await client.post("/links", headers=t["meena_h"], json={
        "workspace_id": t["workspace_id"], "destination": "javascript:alert(1)",
    })
    assert r.status_code == 422 and "destination" in r.json()["error"]["fields"]
