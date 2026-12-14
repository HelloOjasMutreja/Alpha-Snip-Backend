import httpx

from app.main import app
from helpers import PASSWORD, admin_with_member, last_invite_token


async def test_disabled_users_open_session_gets_401_on_the_next_request(client, outbox):
    admin_headers, _, meena = await admin_with_member(client, outbox)
    r = await client.post(f"/invites/{last_invite_token(outbox)}/accept", json={"password": PASSWORD})
    meena_headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    # A second client: Meena's own browser, separate from the admin's.
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as meena_client:
        assert (await meena_client.get("/auth/me", headers=meena_headers)).status_code == 200

        r = await client.patch(f"/admin/users/{meena['id']}", headers=admin_headers, json={"status": "disabled"})
        assert r.status_code == 200 and r.json()["status"] == "disabled"

        r = await meena_client.get("/auth/me", headers=meena_headers)
        assert r.status_code == 401


async def test_members_cannot_use_the_admin_console(client, outbox):
    _, _, _ = await admin_with_member(client, outbox)
    r = await client.post(f"/invites/{last_invite_token(outbox)}/accept", json={"password": PASSWORD})
    meena_headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = await client.get("/admin/users", headers=meena_headers)
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
