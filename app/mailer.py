import logging
from email.message import EmailMessage

import aiosmtplib

from app.config import settings
from app.errors import AppError

log = logging.getLogger("snip.mail")


async def send_email(to: str, subject: str, text: str, html: str | None = None) -> None:
    msg = EmailMessage()
    msg["From"] = settings.mail_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)  # plain-text version: always include one
    if html:
        msg.add_alternative(html, subtype="html")  # mail apps show this if they can

    try:
        await aiosmtplib.send(msg, hostname=settings.smtp_host, port=settings.smtp_port, timeout=10)
    except (aiosmtplib.SMTPException, OSError) as e:
        log.exception("Email to %s failed", to)
        raise AppError(503, "EMAIL_UNAVAILABLE", "We couldn't send the email. Try again in a minute.") from e