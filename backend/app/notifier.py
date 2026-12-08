"""Sends alerts by email (SMTP), Telegram push and SMS (Twilio). Each channel is optional."""
import logging
import smtplib
import threading
from email.message import EmailMessage

import httpx

from . import config, db

log = logging.getLogger("notify")


def channels() -> dict[str, bool]:
    return {
        "email": bool(config.SMTP_HOST and config.ALERT_EMAIL_TO),
        "telegram": bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID),
        "sms": bool(config.TWILIO_ACCOUNT_SID and config.TWILIO_AUTH_TOKEN and config.TWILIO_FROM and config.ALERT_SMS_TO),
    }


def _email(subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.SMTP_USER or "coldchain@localhost"
    msg["To"] = ", ".join(config.ALERT_EMAIL_TO)
    msg.set_content(body)
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as s:
        s.starttls()
        if config.SMTP_USER:
            s.login(config.SMTP_USER, config.SMTP_PASSWORD)
        s.send_message(msg)


def _telegram(text: str) -> None:
    r = httpx.post(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                   json={"chat_id": config.TELEGRAM_CHAT_ID, "text": text}, timeout=15)
    r.raise_for_status()


def _sms(text: str) -> None:
    url = f"https://api.twilio.com/2010-04-01/Accounts/{config.TWILIO_ACCOUNT_SID}/Messages.json"
    for to in config.ALERT_SMS_TO:
        r = httpx.post(url, data={"From": config.TWILIO_FROM, "To": to, "Body": text[:320]},
                       auth=(config.TWILIO_ACCOUNT_SID, config.TWILIO_AUTH_TOKEN), timeout=15)
        r.raise_for_status()


def send(subject: str, body: str, alert_id: int | None = None) -> dict[str, str]:
    """Send on every configured channel. Returns {channel: 'ok' | error}."""
    on = channels()
    result: dict[str, str] = {}
    for name, fn in (("email", lambda: _email(subject, body)),
                     ("telegram", lambda: _telegram(f"{subject}\n\n{body}")),
                     ("sms", lambda: _sms(f"{subject}. {body}"))):
        if not on[name]:
            continue
        try:
            fn()
            result[name] = "ok"
        except Exception as e:  # never let a notification failure break monitoring
            result[name] = f"failed: {e}"
            log.warning("%s notification failed: %s", name, e)
    if alert_id is not None:
        sent = ",".join(k for k, v in result.items() if v == "ok")
        with db.session() as c:
            c.execute("UPDATE alerts SET sent_via = ? WHERE id = ?", (sent, alert_id))
    log.info("ALERT %s | %s", subject, result or "no channels configured")
    return result


def send_async(subject: str, body: str, alert_id: int | None = None) -> None:
    threading.Thread(target=send, args=(subject, body, alert_id), daemon=True).start()
