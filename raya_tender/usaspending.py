"""Teaming partners and buyers from USAspending.gov (public, no key).

A new firm with no past performance wins its first government work most often as a subcontractor.
This module lists the companies that won federal IT-services contracts performed in a state (Florida by
default) in the last 12 months, and the agencies that awarded them: the primes to approach for
subcontracting, and the buyers to market to. The award search is a read-only POST (readonly_api).
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import timedelta

from . import readonly_api, settings

URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
STORE = "partners.json"
FIELDS = ["Award ID", "Recipient Name", "Award Amount", "Awarding Agency", "Awarding Sub Agency", "Start Date",
          "End Date", "Description", "NAICS", "recipient_id", "generated_internal_id"]


def search_awards(naics: list[str], state: str = "FL", months: int = 12, small_only: bool = True, pages: int = 2,
                  poster=None) -> list[dict]:
    today = settings.today()
    filters = {"award_type_codes": ["A", "B", "C", "D"], "naics_codes": {"require": naics},
               "place_of_performance_locations": [{"country": "USA", "state": state}],
               "time_period": [{"start_date": (today - timedelta(days=30 * months)).isoformat(),
                                "end_date": today.isoformat()}]}
    if small_only:
        filters["recipient_type_names"] = ["small_business"]
    out: list[dict] = []
    for page in range(1, pages + 1):
        body = {"filters": filters, "fields": FIELDS, "sort": "Award Amount", "order": "desc", "limit": 100,
                "page": page}
        data = poster(body) if poster else json.loads(readonly_api.query(URL, body, timeout=60)[0])
        out += data.get("results") or []
        if not (data.get("page_metadata") or {}).get("hasNext"):
            break
    return out


def summarize(awards: list[dict]) -> dict:
    primes: dict[str, dict] = defaultdict(lambda: {"total": 0.0, "count": 0, "agencies": set(), "examples": [],
                                                   "naics": set(), "recipient_id": None})
    buyers: dict[str, dict] = defaultdict(lambda: {"total": 0.0, "count": 0, "offices": set()})
    for a in awards:
        name = (a.get("Recipient Name") or "").strip()
        amt = float(a.get("Award Amount") or 0)
        agency = a.get("Awarding Agency") or ""
        sub = a.get("Awarding Sub Agency") or ""
        p = primes[name]
        p["total"] += amt
        p["count"] += 1
        p["agencies"].add(sub or agency)
        p["recipient_id"] = p["recipient_id"] or a.get("recipient_id")
        if (a.get("NAICS") or {}).get("code"):
            p["naics"].add(a["NAICS"]["code"])
        if len(p["examples"]) < 3 and a.get("Description"):
            p["examples"].append(a["Description"][:140])
        b = buyers[sub or agency]
        b["total"] += amt
        b["count"] += 1
        b["offices"].add(agency)
    fmt_p = [{"name": k, "total_usd": round(v["total"], 2), "awards": v["count"], "agencies": sorted(v["agencies"])[:5],
              "naics": sorted(v["naics"]), "examples": v["examples"],
              "url": f"https://www.usaspending.gov/recipient/{v['recipient_id']}/latest" if v["recipient_id"] else None}
             for k, v in primes.items() if k]
    fmt_b = [{"name": k, "total_usd": round(v["total"], 2), "awards": v["count"], "parent": sorted(v["offices"])[0]}
             for k, v in buyers.items() if k]
    return {"primes": sorted(fmt_p, key=lambda x: -x["total_usd"]), "buyers": sorted(fmt_b, key=lambda x: -x["total_usd"])}


def refresh(state: str = "FL", poster=None) -> dict:
    naics = list((settings.load_yaml("tender_keywords.yaml").get("naics") or {}).keys())
    awards = search_awards(naics, state=state, poster=poster)
    data = summarize(awards) | {"state": state, "naics": naics, "updated": settings.today().isoformat(),
                                "awards_read": len(awards)}
    settings.FOUND.mkdir(parents=True, exist_ok=True)
    (settings.FOUND / STORE).write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


def load() -> dict:
    p = settings.FOUND / STORE
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
