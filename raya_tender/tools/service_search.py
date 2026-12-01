"""ServiceSearchTool: fuzzy search over the Raya Digital / ADAM Data Services service catalog."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Any

from crewai.tools import BaseTool
from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from .. import settings
from ._base import logged_call, to_text

# Words that appear in almost every requirement and carry no signal.
STOPWORDS = {"the", "a", "an", "of", "for", "and", "or", "with", "to", "in", "on", "by", "as", "is", "be", "are", "all",
             "services", "service", "support", "solution", "solutions", "system", "systems", "provide", "provider",
             "professional", "project", "contractor", "shall", "will", "including", "include", "new", "existing",
             "city", "county", "state", "department", "agency", "office", "program", "management", "requirements",
             "required", "request", "proposal", "proposals", "rfp", "rfq", "itb", "itn", "x", "per"}

# Common abbreviations in solicitations -> words used in the catalog.
SYNONYMS = {
    "ai": ["artificial", "intelligence"],
    "ml": ["machine", "learning"],
    "bi": ["business", "intelligence", "dashboard"],
    "etl": ["pipeline", "integration"],
    "crm": ["customer", "relationship"],
    "llm": ["language", "model", "generative"],
    "genai": ["generative"],
    "rpa": ["automation", "robotic"],
    "iot": ["internet", "things", "sensor"],
    "vr": ["virtual", "reality", "immersive"],
    "ar": ["augmented", "reality"],
    "sms": ["text", "messaging"],
    "cms": ["content", "website"],
    "ux": ["design"],
    "ui": ["design"],
    "web": ["website"],
    "app": ["application"],
    "apps": ["application"],
    "chatbot": ["chat", "bot", "virtual", "agent"],
}


@lru_cache(maxsize=1)
def load_catalog() -> dict:
    with open(settings.KNOWLEDGE / "service_catalog.json", encoding="utf-8") as f:
        return json.load(f)


def load_services() -> list[dict]:
    return load_catalog()["services"]


def get_service(service_id: str) -> dict | None:
    return next((s for s in load_services() if s["id"].lower() == (service_id or "").lower()), None)


def get_package(package_id: str) -> dict | None:
    return next((p for p in load_catalog().get("packages", []) if p["id"].lower() == (package_id or "").lower()), None)


def not_offered_hits(text: str) -> list[str]:
    low = f" {(text or '').lower()} "
    return [w for w in load_catalog().get("not_offered", []) if f" {w} " in low or f" {w}s " in low]


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:[-/][a-z0-9]+)*", (text or "").lower())


def _split(tokens: list[str]) -> set[str]:
    out = set()
    for t in tokens:
        out.add(t)
        out.update(p for p in re.split(r"[-/]", t) if p)
    return out


def _hit(token: str, vocab: set[str]) -> bool:
    if token in vocab:
        return True
    if len(token) < 5:
        return False
    return any(len(v) >= 5 and fuzz.ratio(token, v) >= 88 for v in vocab)


def score_service(query: str, s: dict) -> int:
    """0-100: how much of the request this service covers (recall), plus phrase bonuses."""
    q = [t for t in _split(_tokens(query)) if t not in STOPWORDS and not t.isdigit()]
    if not q:
        return 0
    name_v = _split(_tokens(s["name"]))
    kw_v = _split(_tokens(" ".join(s.get("keywords") or [])))
    desc_v = _split(_tokens(s.get("description") or ""))
    pts, maxpts = 0.0, 0.0
    for t in q:
        maxpts += 3
        alts = [t] + SYNONYMS.get(t, [])
        if any(_hit(a, name_v) for a in alts):
            pts += 3
        elif any(_hit(a, kw_v) for a in alts):
            pts += 2.6
        elif any(_hit(a, desc_v) for a in alts):
            pts += 1.2
    token_score = 100 * pts / maxpts
    ql = " " + " ".join(_tokens(query)) + " "
    phrases = sum(1 for k in (s.get("keywords") or []) if " " in k.strip() and f" {k.strip().lower()} " in ql)
    singles = sum(1 for k in (s.get("keywords") or []) if " " not in k.strip() and f" {k.strip().lower()} " in ql)
    bonus = 12 * phrases + 6 * min(singles, 3)
    # A requirement that names the service's own terms is a match even when it has many other words
    # ("Build an AI chatbot that answers resident questions 24/7").
    keyword_score = (55 + 15 * phrases + 8 * min(singles, 3)) if (phrases or singles) else 0
    return int(max(0, min(100, round(max(0.85 * token_score + bonus, keyword_score)))))


def search_services(query: str, category: str | None = None, top_k: int = 5) -> list[dict]:
    results = []
    for s in load_services():
        if category and s["category"].lower() != category.lower():
            continue
        sc = score_service(query, s)
        if sc > 0:
            results.append({"id": s["id"], "name": s["name"], "brand": s["brand"], "category": s["category"],
                            "score": sc, "description": s.get("description"), "delivery": s.get("delivery"),
                            "naics": s.get("naics"), "unit": s.get("unit", "project"),
                            "default_staffing": s.get("default_staffing")})
    results.sort(key=lambda r: (-r["score"], r["name"]))
    out = results[: max(1, int(top_k))]
    gaps = not_offered_hits(query)
    if gaps and out:
        out[0] = out[0] | {"not_offered_words": gaps}
    return out


class ServiceSearchInput(BaseModel):
    query: str = Field(..., description="Requirement wording, e.g. 'redesign the county website to WCAG 2.1 AA'")
    category: str | None = Field(None, description="Optional exact category name")
    top_k: int = Field(5, description="How many services to return")


class ServiceSearchTool(BaseTool):
    name: str = "service_search"
    description: str = ("Search the company's service catalog (Raya Digital and ADAM Data Services). Returns ranked "
                        "services with a 0-100 match score, delivery model and default staffing.")
    args_schema: type[BaseModel] = ServiceSearchInput

    def _run(self, **kwargs: Any) -> str:
        return to_text(logged_call(self.name, search_services, **kwargs))
