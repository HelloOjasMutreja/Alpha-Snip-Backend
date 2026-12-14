"""Sign in with Google (OAuth 2.0 authorization-code flow + OpenID Connect).

1. GET /auth/google/start    → we send the browser to Google with a signed `state`.
2. Google sends it back to   GET /auth/google/callback?code=…&state=…
3. We swap the code for tokens (server to server, with our client secret), read the verified email
   from the id_token, find that *existing, active* Snip user, and start a session.
4. We send the browser to the app: {app_url}/auth/google#token=…  (a #fragment never reaches any server log).

Google only proves who someone is. Whether they may use Snip is still our decision: no account → no entry.
"""
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import jwt
from fastapi import APIRouter
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from app.config import settings
from app.db import DB
from app.models import User
from app.routers.auth import start_session

router = APIRouter(prefix="/auth/google", tags=["auth"])

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}


def back_to_app(**fragment: str) -> RedirectResponse:
    return RedirectResponse(f"{settings.app_url}/auth/google#{urlencode(fragment)}", status_code=302)


@router.get("/start")
async def google_start():
    if not settings.google_client_id:
        return back_to_app(error="Google sign-in isn't set up on this server yet.")
    # `state` protects the callback from forged requests: only a state we signed in the last 10 minutes is accepted.
    state = jwt.encode({"typ": "google_state", "nonce": secrets.token_urlsafe(16),
                        "exp": datetime.now(timezone.utc) + timedelta(minutes=10)}, settings.jwt_secret, algorithm="HS256")
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
    }
    return RedirectResponse(f"{AUTH_URL}?{urlencode(params)}", status_code=302)


@router.get("/callback")
async def google_callback(db: DB, code: str = "", state: str = "", error: str = ""):
    if error:                                   # e.g. the person pressed Cancel on Google's screen
        return back_to_app(error="Google sign-in was cancelled.")
    try:
        claims = jwt.decode(state, settings.jwt_secret, algorithms=["HS256"])
        assert claims.get("typ") == "google_state"
    except Exception:
        return back_to_app(error="That sign-in attempt expired. Please try again.")

    try:
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.post(TOKEN_URL, data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
            })
        r.raise_for_status()
        id_token = r.json()["id_token"]
    except Exception:
        return back_to_app(error="Couldn't reach Google. Please try again.")

    # The id_token came straight from Google's token endpoint over HTTPS, so OpenID Connect lets us skip the
    # signature check; we still check who issued it and who it's for.
    info = jwt.decode(id_token, options={"verify_signature": False})
    if info.get("iss") not in GOOGLE_ISSUERS or info.get("aud") != settings.google_client_id:
        return back_to_app(error="Google's answer didn't check out. Please try again.")
    if not info.get("email_verified"):
        return back_to_app(error="Your Google email isn't verified.")

    email = info["email"].lower()
    # joinedload: start_session reads user.company, and async code can't lazy-load it later.
    user = await db.scalar(select(User).options(joinedload(User.company)).where(func.lower(User.email) == email))
    if user is None:
        return back_to_app(error=f"{email} isn't on Snip. Ask your company's admin for an invite.")
    if user.disabled_at is not None:
        return back_to_app(error="Your account is disabled. Contact your admin.")
    if user.activated_at is None:
        return back_to_app(error="Accept your invite email first, then you can use Google to sign in.")

    session = await start_session(db, user)
    return back_to_app(token=session.access_token)
