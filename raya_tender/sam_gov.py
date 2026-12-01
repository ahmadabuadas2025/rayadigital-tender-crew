"""SAM.gov Contract Opportunities through the public Get Opportunities API (GET, read-only).

Needs SAM_API_KEY in .env: sign in at sam.gov, open your profile, "Public API Key". A key from an
account with no entity role allows about 10 requests a day; once ADAM Data Services is registered
and the user has an entity role, the limit is about 1,000 a day. So the search makes one request per
NAICS code and caches each answer for 6 hours.
"""
from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.parse
from datetime import date, timedelta
from typing import Any

from . import fetch, settings

SEARCH = "https://api.sam.gov/opportunities/v2/search"
CACHE_HOURS = 6


def api_key() -> str:
    v = (os.getenv("SAM_API_KEY") or "").strip()
    return "" if v.startswith("#") else v


def enabled() -> bool:
    return bool(api_key())


def _cache_file():
    return settings.FOUND / "sam_cache.json"


def _load_cache() -> dict:
    p = _cache_file()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save_cache(c: dict) -> None:
    settings.FOUND.mkdir(parents=True, exist_ok=True)
    _cache_file().write_text(json.dumps(c), encoding="utf-8")


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def card(o: dict) -> dict:
    """One SAM notice -> an opportunity card."""
    path = [p.strip() for p in (o.get("fullParentPathName") or "").split(".") if p.strip()]
    dept = path[0].title() if path else None
    office = path[-1].title() if len(path) > 1 else None
    buyer = " / ".join(x for x in dict.fromkeys([dept, office]) if x) or (o.get("organizationType") or "Federal agency")
    pop = o.get("placeOfPerformance") or {}
    city = ((pop.get("city") or {}).get("name") or "").title()
    state = (pop.get("state") or {}).get("code") or ""
    poc = (o.get("pointOfContact") or [{}])[0] or {}
    nid = o.get("noticeId") or ""
    return {
        "id": f"sam-{nid}", "ref": o.get("solicitationNumber") or nid, "notice_id": nid,
        "title": (o.get("title") or "").strip(), "url": o.get("uiLink") or f"https://sam.gov/opp/{nid}/view",
        "buyer": buyer, "published": (o.get("postedDate") or "")[:10] or None,
        "closes": (o.get("responseDeadLine") or "")[:10] or None,
        "notice_type": o.get("type"), "set_aside": o.get("typeOfSetAsideDescription"),
        "naics": o.get("naicsCode"), "psc": o.get("classificationCode"),
        "location": ", ".join(x for x in (city, state) if x) or None, "state": state or None,
        "contact_name": poc.get("fullName"), "contact_email": poc.get("email"), "contact_phone": poc.get("phone"),
        "description_url": o.get("description") if str(o.get("description", "")).startswith("http") else None,
        "sector": "federal", "source": "SAM.gov", "tags": [],
    }


def search_naics(ncode: str, since: date, until: date, getter=None, limit: int = 1000) -> list[dict]:
    """Active notices for one NAICS code posted between since and until (cached 6 hours)."""
    key = f"{ncode}|{since}|{until}"
    cache = _load_cache()
    hit = cache.get(key)
    if hit and time.time() - hit["at"] < CACHE_HOURS * 3600:
        return hit["items"]
    q = urllib.parse.urlencode({"api_key": api_key(), "postedFrom": since.strftime("%m/%d/%Y"),
                                "postedTo": until.strftime("%m/%d/%Y"), "ncode": ncode, "limit": limit, "offset": 0})
    data = (getter or fetch.get_json)(f"{SEARCH}?{q}")
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(str(data.get("error"))[:200])
    items = [card(o) for o in (data or {}).get("opportunitiesData") or [] if str(o.get("active", "Yes")) != "No"]
    cache[key] = {"at": time.time(), "items": items}
    # keep the cache small
    cache = dict(sorted(cache.items(), key=lambda kv: kv[1]["at"])[-60:])
    _save_cache(cache)
    return items


def description(desc_url: str | None, getter=None) -> str:
    """The notice's full description text (one more request)."""
    if not desc_url or not enabled():
        return ""
    sep = "&" if "?" in desc_url else "?"
    try:
        data: Any = (getter or fetch.get_json)(f"{desc_url}{sep}api_key={api_key()}")
    except Exception:  # noqa: BLE001
        return ""
    return _text(data.get("description", "") if isinstance(data, dict) else str(data))[:12000]


def window(days: int, today: date | None = None) -> tuple[date, date]:
    t = today or settings.today()
    return t - timedelta(days=days - 1), t
