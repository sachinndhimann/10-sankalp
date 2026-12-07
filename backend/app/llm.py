"""A thin call to the Anthropic Messages API. Everything works without a key (see `basic` fallbacks)."""
import json
import re
from datetime import date

import requests
from fastapi import HTTPException

from .config import settings

_usage: dict[tuple[int, str], int] = {}  # (user id, day) -> calls. Per process: a soft guard against runaway cost, not a quota.


def available() -> bool:
    return bool(settings.anthropic_api_key)


def _charge(user_id: int) -> None:
    key = (user_id, date.today().isoformat())
    for k in [k for k in _usage if k[1] != key[1]]:
        del _usage[k]
    if _usage.get(key, 0) >= settings.llm_daily_limit:
        raise HTTPException(429, "Daily AI limit reached. Try again tomorrow.")
    _usage[key] = _usage.get(key, 0) + 1


def complete(user_id: int, system: str, prompt: str, max_tokens: int = 900) -> str | None:
    """Return the model's text, or None when no API key is set or the call fails (callers then fall back)."""
    if not available():
        return None
    _charge(user_id)
    try:
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": settings.llm_model, "max_tokens": max_tokens, "system": system, "messages": [{"role": "user", "content": prompt}]},
            timeout=40,
        )
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text").strip() or None
    except (requests.RequestException, ValueError):
        return None


def extract_json(text: str | None) -> dict | None:
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None
