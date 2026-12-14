from helpers import sign_in, signup


async def test_admin_sees_only_their_company_and_cannot_change_self(client, outbox):
    a = (await signup(client)).json()
    b = (await signup(client)).json()
    headers = await sign_in(client, outbox, a["admin_email"])

    r = await client.get("/admin/users", headers=headers)
    assert r.status_code == 200
    assert [u["email"] for u in r.json()] == [a["admin_email"]]          # company B is invisible

    r = await client.patch(f"/admin/users/{b['admin_id']}", json={"status": "disabled"}, headers=headers)
    assert r.status_code == 404                                          # not "forbidden": it doesn't exist for A

    r = await client.patch(f"/admin/users/{a['admin_id']}", json={"role": "viewer"}, headers=headers)
    assert r.status_code == 400 and r.json()["error"]["code"] == "CANNOT_CHANGE_SELF"


async def test_admin_console_needs_a_token(client):
    assert (await client.get("/admin/users")).status_code == 401
