from helpers import PASSWORD, admin_with_member, last_invite_token


async def test_resend_replaces_the_old_link_and_the_new_one_works_once(client, outbox):
    headers, _, meena = await admin_with_member(client, outbox)
    first = last_invite_token(outbox)

    r = await client.post(f"/admin/users/{meena['id']}/resend", headers=headers)
    assert r.status_code == 200 and r.json()["status"] == "invite_sent"
    second = last_invite_token(outbox)
    assert second != first

    r = await client.get(f"/invites/{first}")
    assert r.status_code == 410 and r.json()["error"]["code"] == "INVITE_REPLACED"
    assert "already replaced" in r.json()["error"]["message"]

    r = await client.post(f"/invites/{second}/accept", json={"password": PASSWORD})
    assert r.status_code == 200 and r.json()["access_token"]

    r = await client.post(f"/invites/{second}/accept", json={"password": PASSWORD})
    assert r.status_code == 410 and r.json()["error"]["code"] == "INVITE_USED"
    assert "already used" in r.json()["error"]["message"]


async def test_invite_only_goes_to_the_company_domain(client, outbox):
    headers, _, _ = await admin_with_member(client, outbox)
    r = await client.post("/admin/users", headers=headers,
                          json={"email": "ravi@elsewhere-snip-test.com", "full_name": "Ravi K", "role": "viewer"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "WRONG_DOMAIN"


async def test_revoke_kills_the_link_and_status_follows(client, outbox):
    headers, _, meena = await admin_with_member(client, outbox)
    token = last_invite_token(outbox)

    r = await client.post(f"/admin/users/{meena['id']}/revoke", headers=headers)
    assert r.json()["status"] == "invite_revoked"
    r = await client.get(f"/invites/{token}")
    assert r.status_code == 410 and r.json()["error"]["code"] == "INVITE_REVOKED"

    r = await client.post(f"/admin/users/{meena['id']}/resend", headers=headers)   # "Invite again"
    assert r.json()["status"] == "invite_sent"
    assert (await client.get(f"/invites/{last_invite_token(outbox)}")).status_code == 200


async def test_weak_password_is_refused_on_accept(client, outbox):
    await admin_with_member(client, outbox)
    r = await client.post(f"/invites/{last_invite_token(outbox)}/accept", json={"password": "meena12345"})
    assert r.status_code == 422 and "password" in r.json()["error"]["fields"]
