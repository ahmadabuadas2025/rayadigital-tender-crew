"""City, county, school, nonprofit and private RFPs through a web-search API.

Many local buyers publish on their own sites or on bid platforms that need a login (DemandStar,
BidNet, Bonfire). The app asks a web-search API (Serper, Google results) for recent RFPs using the
queries in knowledge/tender_keywords.yaml. Only the result title, snippet and link are kept; result
pages are not crawled. The AI match check then decides which results are real, current requests.

Needs SERPER_API_KEY in .env (free tier at serper.dev). Without it this source is skipped.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.parse

from . import readonly_api, settings

URL = "https://google.serper.dev/search"
RECENCY = {1: "qdr:d", 7: "qdr:w", 30: "qdr:m"}
SKIP_DOMAINS = ("sam.gov", "myfloridamarketplace.com")  # already searched directly


def enabled() -> bool:
    return bool(os.getenv("SERPER_API_KEY"))


def queries() -> list[str]:
    return settings.load_yaml("tender_keywords.yaml").get("web_queries") or []


def search(query: str, days: int = 30, num: int = 10) -> list[dict]:
    """One web search, restricted to results from the last `days`. Returns opportunity cards."""
    key = os.getenv("SERPER_API_KEY")
    if not key:
        raise RuntimeError("SERPER_API_KEY is not set")
    raw, _ = readonly_api.query(URL, {"q": query, "gl": "us", "hl": "en", "num": num,
                                      "tbs": RECENCY.get(days, "qdr:m")}, {"X-API-KEY": key})
    out = []
    for r in json.loads(raw).get("organic", []):
        link = r.get("link") or ""
        host = urllib.parse.urlparse(link).netloc.lower()
        if not link or any(host.endswith(d) for d in SKIP_DOMAINS):
            continue
        rid = "web-" + hashlib.sha1(link.encode()).hexdigest()[:10]
        out.append({"id": rid, "ref": rid, "title": (r.get("title") or "").strip(), "url": link,
                    "snippet": (r.get("snippet") or "").strip(), "date_text": r.get("date"), "buyer": None,
                    "published": None, "closes": None, "activity": None, "tags": [],
                    "source": "web search" if host.endswith("google.com") else host,  # Google redirect links
                    "sector": "other", "query": query})
    return out


def search_all(days: int, run=None, delay: float = 1.0) -> dict[str, dict]:
    found: dict[str, dict] = {}
    qs = queries()
    for n, q in enumerate(qs, 1):
        if run:
            run.emit("tool_called", f"web search: {q}", agent="scout", tool="web_search", args={"query": q})
        try:
            cards = search(q, days)
        except Exception as e:  # noqa: BLE001
            if run:
                run.emit("tool_result", f"Web search '{q}' failed: {str(e)[:120]}", agent="scout", tool="web_search")
            continue
        for c in cards:
            found.setdefault(c["id"], c)
        if run:
            run.emit("tool_result", f"Web '{q}': {len(cards)} results", agent="scout", tool="web_search",
                     progress=[n, len(qs)])
        time.sleep(delay)
    return found
