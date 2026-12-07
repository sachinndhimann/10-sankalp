"""Optional email through Resend (https://resend.com): used only as a fallback for reminders."""
import requests

from .config import settings


def configured() -> bool:
    return bool(settings.resend_api_key and settings.email_from)


def send(to: str, subject: str, text: str) -> bool:
    if not configured() or not to:
        return False
    try:
        r = requests.post("https://api.resend.com/emails", timeout=15, headers={"Authorization": f"Bearer {settings.resend_api_key}"},
                          json={"from": settings.email_from, "to": [to], "subject": subject, "text": text})
        return r.status_code < 300
    except requests.RequestException:
        return False
