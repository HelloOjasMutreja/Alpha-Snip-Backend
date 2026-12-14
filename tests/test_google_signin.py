"""Sign in with Google: Google's token endpoint is faked, everything else is real."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import jwt
import pytest

from app.config import settings
from app.routers import google
from helpers import team

CLIENT_ID = "test-client.apps.googleusercontent.com"


@pytest.fixture
def fake_google(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "google_client_secret", "test-secret")
    monkeypatch.setattr(settings, "google_redirect_uri", "https://example.ngrok-free.dev/auth/google/callback")
    answer = {}

    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {"id_token": jwt.encode(answer, "google-key", algorithm="HS256")}

    class FakeClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def post(self, url, data): return FakeResponse()

    monkeypatch.setattr(google.httpx, "AsyncClient", FakeClient)
    return answer


async def run_flow(client, answer, email, verified=True):
    answer.update({"iss": "https://accounts.google.com", "aud": CLIENT_ID, "email": email, "email_verified": verified})
    r = await client.get("/auth/google/start")
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    r = await client.get("/auth/google/callback", params={"code": "abc", "state": state})
    assert r.status_code == 302
    return parse_qs(urlparse(r.headers["location"]).fragment)


async def test_existing_active_user_gets_a_working_session(client, outbox, fake_google):
    t = await team(client, outbox)
    me = (await client.get("/auth/me", headers=t["meena_h"])).json()
    out = await run_flow(client, fake_google, me["email"].upper())   # Google's case doesn't matter
    r = await client.get("/auth/me", headers={"Authorization": f"Bearer {out['token'][0]}"})
    assert r.status_code == 200 and r.json()["id"] == t["meena_id"]


async def test_unknown_or_unverified_email_is_refused(client, outbox, fake_google):
    out = await run_flow(client, fake_google, "stranger@gmail.com")
    assert "isn't on Snip" in out["error"][0] and "token" not in out
    out = await run_flow(client, fake_google, "stranger@gmail.com", verified=False)
    assert "isn't verified" in out["error"][0]


async def test_forged_or_expired_state_is_refused(client, fake_google):
    r = await client.get("/auth/google/callback", params={"code": "abc", "state": "made-up"})
    assert "expired" in parse_qs(urlparse(r.headers["location"]).fragment)["error"][0]
    old = jwt.encode({"typ": "google_state", "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
                     settings.jwt_secret, algorithm="HS256")
    r = await client.get("/auth/google/callback", params={"code": "abc", "state": old})
    assert "expired" in parse_qs(urlparse(r.headers["location"]).fragment)["error"][0]
