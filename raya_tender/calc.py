"""Market rate check against GSA CALC (public ceiling rates on GSA schedules, no key, GET only).

For one labor category this returns the 25th, 50th and 75th percentile of small-business ceiling rates,
so the pricing analyst can see whether a burdened rate is competitive. Results are cached for a week
in tenders/found/calc_cache.json. Any network failure just means "no market data".
"""
from __future__ import annotations

import json
import time
import urllib.parse

from . import settings

URL = "https://api.gsa.gov/acquisition/calc/v3/api/ceilingrates/"
CACHE_DAYS = 7
# Our labor category -> CALC search words.
KEYWORDS = {
    "Project Manager": "project manager", "Business Analyst": "business analyst",
    "Software Developer": "software developer", "Web Developer": "web developer", "UX/UI Designer": "ux designer",
    "Data Engineer": "data engineer", "Data Analyst": "data analyst", "Data Scientist/ML Engineer": "data scientist",
    "AI/Automation Engineer": "machine learning engineer", "Cloud/DevOps Engineer": "devops engineer",
    "Salesforce Consultant": "salesforce developer", "CRM Consultant": "crm consultant",
    "IoT/Controls Engineer": "iot engineer", "Cybersecurity Analyst": "cybersecurity analyst",
    "QA Tester": "quality assurance analyst", "Technical Trainer": "technical trainer",
    "Help Desk Specialist": "help desk", "Digital Marketing Specialist": "digital marketing",
}


def _cache_path():
    return settings.FOUND / "calc_cache.json"


def _load() -> dict:
    p = _cache_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save(cache: dict) -> None:
    settings.FOUND.mkdir(parents=True, exist_ok=True)
    _cache_path().write_text(json.dumps(cache, indent=1), encoding="utf-8")


def _get(keyword: str, page: int) -> dict:
    from .fetch import get_json
    q = urllib.parse.urlencode({"keyword": keyword, "page": page, "page_size": 500})
    return get_json(f"{URL}?{q}")


def percentiles(prices: list[float]) -> dict | None:
    p = sorted(x for x in prices if x and x > 0)
    if len(p) < 5:
        return None
    pick = lambda q: round(p[min(len(p) - 1, int(q * (len(p) - 1)))], 2)  # noqa: E731
    return {"p25": pick(0.25), "median": pick(0.5), "p75": pick(0.75), "n": len(p)}


def market_rates(labor_category: str, getter=None) -> dict | None:
    """{p25, median, p75, n, keyword} of small-business GSA ceiling rates, or None."""
    keyword = KEYWORDS.get(labor_category, labor_category.lower())
    cache = _load()
    hit = cache.get(keyword)
    if hit and time.time() - hit.get("at", 0) < CACHE_DAYS * 86400:
        return hit.get("stats")
    getter = getter or _get
    prices: list[float] = []
    try:
        for page in (1, 2, 3):
            data = getter(keyword, page)
            hits = [h["_source"] for h in data.get("hits", {}).get("hits", [])]
            prices += [h.get("current_price") for h in hits
                       if h.get("business_size") == "S" and not h.get("security_clearance")]
            if len(hits) < 500:
                break
    except Exception:  # noqa: BLE001 - market data is optional
        return None
    stats = percentiles(prices)
    if stats:
        stats["keyword"] = keyword
    cache[keyword] = {"at": time.time(), "stats": stats}
    try:
        _save(cache)
    except OSError:
        pass
    return stats
