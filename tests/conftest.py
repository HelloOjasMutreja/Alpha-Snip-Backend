import httpx
import pytest
from sqlalchemy import text

import app.routers.auth as auth_routes
import app.routers.invites as invite_routes
from app.db import engine
from app.main import app


@pytest.fixture
def outbox(monkeypatch):
    """Swap the real mailer for a list, so tests can read the codes."""
    sent = []

    async def fake_send_email(to, subject, text, html=None):
        sent.append({"to": to, "subject": subject, "text": text})

    monkeypatch.setattr(auth_routes, "send_email", fake_send_email)
    monkeypatch.setattr(invite_routes, "send_email", fake_send_email)
    return sent


@pytest.fixture
async def client():
    # Calls the app in-process: no server, no network.
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture(scope="session", autouse=True)
async def remove_test_data():
    yield  # all tests run here
    test_companies = "(SELECT id FROM companies WHERE email_domain LIKE '%.snip-test.com')"
    async with engine.begin() as conn:
        await conn.execute(text("SELECT set_config('app.system', 'on', true)"))  # bypass row-level security
        # Children first: links and workspaces point at users and companies with RESTRICT.
        for table in ("clicks", "link_shares", "links", "workspace_members", "workspaces"):
            await conn.execute(text(f"DELETE FROM {table} WHERE company_id IN {test_companies}"))
        await conn.execute(text(f"DELETE FROM users WHERE company_id IN {test_companies}"))
        await conn.execute(text("DELETE FROM companies WHERE email_domain LIKE '%.snip-test.com'"))
    await engine.dispose()
