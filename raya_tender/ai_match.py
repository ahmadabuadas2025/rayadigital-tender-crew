"""AI match check: a language model rates how closely each candidate fits the company's work.

The keyword score is fast and free but literal. The model reads the title (and the description or
web snippet) the way a bid manager at Raya Digital would, and returns a match % and a short reason.
To keep it cheap, only plausible candidates are sent, in batches of 20 (about 3,000 tokens a batch).
It uses the same model chain as the crew (LLM_PROVIDERS in .env). Without a model, keyword scores stay.
"""
from __future__ import annotations

import json
import re
import time

from . import settings

BATCH = 20

PROFILE = (
    "ADAM Data Services, LLC (brand Raya Digital) is a new small business in Tampa, Florida (formed 2022, no "
    "past performance, no security clearances, no SBA certifications such as 8(a)/WOSB/HUBZone/SDVOSB). It "
    "delivers IT services remotely nationwide: website design, hosting and maintenance; AI receptionists and "
    "chatbots; CRM, appointment booking, SMS and email marketing automation; data engineering and pipelines; BI "
    "dashboards and analytics; data science, machine learning and generative AI agents; cloud migration and "
    "DevOps (AWS, Azure, GCP); custom software and web applications; Salesforce (via a bench expert); IoT data "
    "integration; VR training simulations; IT and data strategy consulting and training. It does NOT resell "
    "hardware or software licences, do construction, cabling, telecom, security operations centres, ERP "
    "(SAP/Oracle) implementations, staff augmentation of cleared personnel, or large help desks."
)

INSTRUCTIONS = (
    "Rate each item for how closely it matches work this company could win.\n"
    "100 = a small or mid-size services contract squarely in its services (e.g. website redesign for a city, a "
    "data dashboard, an AI chatbot, a data pipeline), small business set-aside or open to small firms. "
    "80 = clearly its services but larger or with a partner needed. 60 = sources sought / RFI in its services "
    "(worth a capability response). 40 = IT but mostly outside its services. 20 = needs clearance, a certification "
    "set-aside, or is a product/licence purchase. 0 = unrelated.\n"
    "For web results also decide whether it is a real, current request to buy (RFP, RFQ, ITB, ITN, RFI, bid) in "
    "the United States, not news, a job advert, a vendor's marketing page or a past award, and the buyer sector.\n"
    "Return only a JSON array, one object per item, no other text: "
    '[{"id": "...", "match": 0-100, "opportunity": true/false, '
    '"sector": "federal" | "state" | "local" | "education" | "private" | "other", "buyer": "name or null", '
    '"reason": "max 15 words"}]'
)


def available() -> bool:
    return bool(settings.llm_candidates())


def _items_text(items: list[dict]) -> str:
    rows = []
    for c in items:
        row = {"id": c["id"], "title": (c.get("title") or "")[:220], "buyer": c.get("buyer"),
               "source": c.get("source"), "type": c.get("notice_type"), "set_aside": c.get("set_aside"),
               "naics": c.get("naics")}
        text = c.get("snippet") or c.get("excerpt")
        if text:
            row["text"] = text[:300]
        rows.append(row)
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)


def _parse(text: str) -> list[dict]:
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return [d for d in data if isinstance(d, dict) and d.get("id")]


def _ask(prompt: str, run=None) -> str:
    """Call the first model in the chain that still has quota."""
    from .crew import build_llm, is_provider_exhausted  # heavy import, only when the AI check runs
    last: Exception | None = None
    for cfg in settings.llm_candidates():
        try:
            return str(build_llm(cfg | {"max_tokens": 2500}).call(prompt))
        except Exception as e:  # noqa: BLE001
            if not is_provider_exhausted(e):
                raise
            last = e
            if run:
                run.emit("tool_result", f"{cfg['provider']} is out of quota; trying the next model", agent="scout",
                         tool="ai_match")
    raise RuntimeError(f"no model available: {last}")


def rate(items: list[dict], run=None, ask=None, pause: float = 2.0) -> dict[str, dict]:
    """{id: {match, opportunity, sector, buyer, reason}} for the items the model rated."""
    ask = ask or (lambda p: _ask(p, run))
    out: dict[str, dict] = {}
    batches = [items[i:i + BATCH] for i in range(0, len(items), BATCH)]
    for n, batch in enumerate(batches, 1):
        if run:
            run.emit("tool_called", f"AI match check, batch {n} of {len(batches)}", agent="scout", tool="ai_match",
                     args={"items": len(batch)})
        prompt = f"{PROFILE}\n\n{INSTRUCTIONS}\n\nItems (one JSON object per line):\n{_items_text(batch)}"
        try:
            rated = _parse(ask(prompt))
        except Exception as e:  # noqa: BLE001 - keep the keyword scores for this batch
            if run:
                run.emit("tool_result", f"AI check skipped: {str(e)[:140]}", agent="scout", tool="ai_match")
            break
        ids = {c["id"] for c in batch}
        for r in rated:
            if str(r["id"]) in ids:
                try:
                    match = max(0, min(100, int(r.get("match", 0))))
                except (TypeError, ValueError):
                    continue
                out[str(r["id"])] = {"match": match, "opportunity": bool(r.get("opportunity", True)),
                                     "sector": r.get("sector") or "unknown", "buyer": r.get("buyer"),
                                     "reason": str(r.get("reason") or "")[:160]}
        if run:
            run.emit("tool_result", f"AI rated {len(rated)} of {len(batch)} items", agent="scout", tool="ai_match",
                     progress=[n, len(batches)])
        if n < len(batches):
            time.sleep(pause)
    return out
