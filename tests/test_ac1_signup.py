from helpers import PASSWORD, new_domain, signup


async def test_public_email_domain_is_refused(client):
    r = await client.post("/auth/signup", json={
        "full_name": "Asha Rao", "email": "asha@gmail.com", "company_name": "Anything",
        "password": PASSWORD, "accept_terms": True,
    })
    assert r.status_code == 422
    assert "work email" in r.json()["error"]["fields"]["email"]


async def test_existing_domain_is_told_to_ask_their_admin(client):
    domain = new_domain()
    assert (await signup(client, domain)).status_code == 201
    r = await signup(client, domain, name="Ravi Kumar", local="ravi")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "DOMAIN_TAKEN"
    assert "ask your admin" in r.json()["error"]["message"].lower()
