"""State of Florida bids from the MyFloridaMarketPlace Vendor Bid System (public, no login).

The portal's own search is a JSON query (POST, read-only, through readonly_api); each bid's detail is
a GET. There are usually only 100-200 open State of Florida advertisements, so the search reads all
open ones in one request and the detail of each relevant-looking one (cached by version).
"""
from __future__ import annotations

import html
import json
import re
import time
from datetime import datetime, timedelta, timezone

from . import fetch, readonly_api, settings

SEARCH = "https://vendor.myfloridamarketplace.com/mfmp/pub/search/bids"
DETAIL = "https://vendor.myfloridamarketplace.com/mfmp/pub/search/bids/detail?id={id}"
PAGE = "https://vendor.myfloridamarketplace.com/search/bids/detail/{id}"
ET = timezone(timedelta(hours=-5))


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def _day(iso: str | None) -> str | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ET).date().isoformat()
    except ValueError:
        return iso[:10]


def card(ad: dict) -> dict:
    aid = ad.get("advertisementId")
    return {"id": f"fl-{aid}", "ref": ad.get("agencyAdNumber") or ad.get("uniqueName") or str(aid),
            "ad_id": aid, "version": ad.get("version"), "title": (ad.get("title") or "").strip(),
            "url": PAGE.format(id=aid), "buyer": ad.get("agency"), "published": _day(ad.get("publishDate")),
            "closes": _day(ad.get("closeDate")), "notice_type": ad.get("type"), "type_id": str(ad.get("typeId")),
            "location": "Florida", "state": "FL", "sector": "state", "source": "MyFloridaMarketPlace", "tags": []}


def open_ads(poster=None) -> list[dict]:
    body = {"pageSize": 500, "type": [], "status": ["OPEN"], "agency": [], "adNumber": "",
            "agencyAdvertisementNumber": "", "title": "", "publishedDate": "", "openDate": "", "endDate": "",
            "commodityCodes": [], "intendsToParticipate": "", "assignee": "", "page": 1}
    if poster:
        data = poster(body)
    else:
        raw, _ = readonly_api.query(SEARCH, body, {"Accept": "application/json"}, timeout=40)
        data = json.loads(raw)
    return [card(a) for a in data or [] if a.get("status") == "OPEN"]


def _cache_file():
    return settings.FOUND / "mfmp_cache.json"


def details(cards: list[dict], getter=None, delay: float = 0.4) -> None:
    """Add description, commodity codes, documents and contact to each card (cached by ad version)."""
    p = _cache_file()
    cache = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    for c in cards:
        key = f"{c['ad_id']}:{c.get('version')}"
        if key not in cache:
            try:
                d = (getter or fetch.get_json)(DETAIL.format(id=c["ad_id"]))
            except Exception:  # noqa: BLE001 - the card alone is still useful
                d = {}
            desc = _text(d.get("description") or "")
            email = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", desc)
            cache[key] = {"excerpt": desc[:6000],
                          "commodity_codes": [f"{x.get('id')} {x.get('value')}" for x in d.get("commodityCodes") or []],
                          "documents": [x.get("description") or x.get("fileName") for x in d.get("docs") or []],
                          "contact_email": email.group(0) if email else None,
                          "questions_by": _day(d.get("responseDate"))}
            if getter is None:
                time.sleep(delay)
        c.update({k: v for k, v in cache[key].items() if v})
    settings.FOUND.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cache), encoding="utf-8")
