"""The public hot path: GET /<code> -> 302 to the destination.

No login, no cache, Postgres only: one read (find the link) and one write (record the click).
Registered last in main.py, so real routes like /health and /docs win.
"""
import hashlib
import logging
import re
from html import escape

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select

from app.config import settings
from app.db import DB, use_identity
from app.models import Click, Link
from app.schemas import ALIAS_RE

log = logging.getLogger("snip.redirect")
router = APIRouter(include_in_schema=False)

# Link-preview bots fetch the URL to draw a card; they get the redirect but aren't counted.
BOTS = re.compile(r"bot|crawler|spider|whatsapp|facebookexternalhit|slack|instagram|telegram|discord|preview",
                  re.IGNORECASE)


def page(status: int, title: str, body: str) -> HTMLResponse:
    html = (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>{title} · Snip</title><body style='font:16px system-ui;max-width:32rem;margin:15vh auto;"
            f"padding:0 1rem;color:#0f172a'><p style='color:#4338ca;font-weight:700'>snip</p>"
            f"<h1>{title}</h1><p style='color:#64748b'>{body}</p></body>")
    return HTMLResponse(html, status_code=status, headers={"Cache-Control": "no-store"})


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "0.0.0.0"
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded and peer in settings.trusted_proxies:  # only our own proxy may tell us the real IP
        return forwarded.split(",")[0].strip()
    return peer


def device_of(user_agent: str) -> str:
    ua = user_agent.lower()
    if "ipad" in ua or "tablet" in ua:
        return "tablet"
    if "mobi" in ua or "android" in ua or "iphone" in ua:
        return "mobile"
    return "desktop"


@router.api_route("/{code}", methods=["GET", "HEAD"])
async def follow(code: str, request: Request, db: DB):
    if not ALIAS_RE.match(code):
        return page(404, "Link not found", "This short link doesn't exist. Check the spelling.")

    # Public and logged-out: a trusted server path, allowed to look up any company's link.
    await use_identity(db, system=True)
    row = (await db.execute(
        select(Link.id, Link.company_id, Link.destination, Link.deleted_at).where(Link.code == code)
    )).first()  # uses the unique index on links.code
    if row is None:
        return page(404, "Link not found", "This short link doesn't exist. Check the spelling.")
    if row.deleted_at is not None:
        return page(410, "This link was removed",
                    f"The owner of <b>{escape(code)}</b> deleted it. Ask them for a new link.")

    user_agent = request.headers.get("user-agent", "")
    if request.method == "GET" and not BOTS.search(user_agent):
        try:  # a lost click is better than a broken link
            db.add(Click(link_id=row.id, company_id=row.company_id, referrer=request.headers.get("referer"),
                         device=device_of(user_agent),
                         ip_hash=hashlib.sha256(f"{settings.jwt_secret}:{client_ip(request)}".encode()).hexdigest()))
            await db.commit()
        except Exception:
            log.exception("Could not record a click for %s", code)
            await db.rollback()

    # 302, never 301: browsers cache a 301 forever, so edits and clicks would be lost.
    return RedirectResponse(row.destination, status_code=302, headers={"Cache-Control": "private, max-age=90"})
