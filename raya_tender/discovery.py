"""Opportunity search: finds US government and private IT-services opportunities without using an LLM.

Sources (all read-only):
1. SAM.gov Contract Opportunities (federal, every state): one API request per NAICS code in
   knowledge/tender_keywords.yaml for notices posted in the last 1, 7 or 30 days. Needs SAM_API_KEY.
2. MyFloridaMarketPlace (State of Florida agencies): every open advertisement, whatever its publish
   date (there are only 100-200), with the detail page of each one that looks relevant.
3. Web search (Serper) for city, county, school, nonprofit and private RFPs. Needs SERPER_API_KEY.

Each opportunity gets a 0-100 % match for the company's work (keywords, NAICS, set-aside, Florida),
optionally refined by the AI match check. LLM calls only happen in that optional check and when a
person chooses "Run the crew" on one opportunity.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import settings
from .events import RunLog

WINDOWS = (1, 7, 30)
STORE = "opportunities.json"
STRONG = 70  # list only opportunities that match the company's work this closely


def norm(text: str) -> str:
    return " " + re.sub(r"\s+", " ", (text or "").lower()) + " "


def keywords() -> dict:
    raw = settings.load_yaml("tender_keywords.yaml")
    # Whole words only (optionally plural): "etl" must not match "wetland".
    terms = lambda xs: [(w, re.compile(r"(?<![a-z0-9])" + re.escape(w.strip().lower()) + r"(?:s|es)?(?![a-z0-9])"))  # noqa: E731
                        for w in xs or [] if w.strip()]
    out = {"families": {name: terms(ws) for name, ws in (raw.get("families") or {}).items()},
           "priority_families": set(raw.get("priority_families") or []),
           "naics": set((raw.get("naics") or {}).keys()),
           "psc": tuple(raw.get("psc_it_prefixes") or []),
           "unspsc": tuple(raw.get("unspsc_it_prefixes") or [])}
    for k in ("service_words", "product_purchase", "off_topic", "barriers", "set_aside_good",
              "set_aside_certified_only", "early_stage", "florida_words", "tampa_bay"):
        out[k] = terms(raw.get(k))
    return out


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------- scoring
def relevance(item: dict, kw: dict | None = None) -> tuple[int, list[str], list[str], list[str]]:
    """How closely an opportunity matches the company's work, 0-100 %.

    Returns (score, matched words, families, notes). 70 %+ needs an IT family word in the title (or a
    matching NAICS/PSC/commodity code) AND signs that services are being bought, with no barrier.
    """
    kw = kw or keywords()
    title = norm(item.get("title"))
    body = norm(" ".join(str(item.get(k) or "") for k in ("title", "snippet", "excerpt")))
    meta = norm(" ".join(str(item.get(k) or "") for k in ("set_aside", "notice_type", "location", "buyer", "state")))
    hits = lambda terms, blob=title: [w.strip() for w, n in terms if n.search(blob)]  # noqa: E731
    fams = {name: hits(terms) for name, terms in kw["families"].items()}
    fams = {k: v for k, v in fams.items() if v}
    body_fams = {name for name, terms in kw["families"].items() if hits(terms, body)} - set(fams)
    naics_ok = str(item.get("naics") or "") in kw["naics"]
    psc_ok = bool(item.get("psc")) and str(item["psc"]).upper().startswith(kw["psc"])
    unspsc_ok = any(str(c).startswith(kw["unspsc"]) for c in item.get("commodity_codes") or [])
    service = hits(kw["service_words"])
    product = hits(kw["product_purchase"])
    off = hits(kw["off_topic"])
    barrier = hits(kw["barriers"], body)
    sa_good = hits(kw["set_aside_good"], meta)
    sa_cert = hits(kw["set_aside_certified_only"], meta)
    early = hits(kw["early_stage"], norm(f"{item.get('notice_type')} {item.get('title')}"))
    florida = hits(kw["florida_words"], meta + title) or item.get("state") == "FL"
    tampa = hits(kw["tampa_bay"], meta + title)
    priority = any(f in kw["priority_families"] for f in fams)

    code_match = naics_ok or psc_ok or unspsc_ok
    score = (45 * bool(fams) + 10 * (len(fams) > 1) + 5 * priority + 20 * bool(service)
             + 20 * code_match + 8 * bool(body_fams) + 8 * bool(sa_good) + 7 * bool(florida) + 5 * bool(tampa)
             + 5 * bool(early) - 30 * bool(product) - 45 * bool(off) - 35 * bool(barrier) - 10 * bool(sa_cert))
    if not fams and not code_match:
        score = min(score, 30 if body_fams else 15)
    elif not fams:
        score = min(score, 60)  # an IT code, but the title does not say which service
    notes = []
    if sa_good:
        notes.append("small business set-aside")
    if sa_cert:
        notes.append("certification set-aside: subcontract route")
    if early:
        notes.append("sources sought / RFI: low effort, builds relationships")
    if barrier:
        notes.append("clearance needed")
    if product:
        notes.append("looks like a product/licence purchase")
    if florida:
        notes.append("Florida")
    words = list(dict.fromkeys(service + [w for ws in fams.values() for w in ws]))
    return max(0, min(100, score)), words, sorted(fams), notes


def tier(score: int) -> str:
    return "high" if score >= STRONG else "medium" if score >= 50 else "low"


# ---------------------------------------------------------------- store
def load_store() -> dict:
    p = settings.FOUND / STORE
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"updated": None, "days": None, "items": {}}


def save_store(store: dict) -> None:
    settings.FOUND.mkdir(parents=True, exist_ok=True)
    (settings.FOUND / STORE).write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- main
def discover(days: int = 7, run: RunLog | None = None, use_ai: bool = True, include_private: bool = True,
             sam_search=None, fl_search=None, fl_details=None, web_searcher=None, ai_rater=None) -> dict:
    """Find open opportunities (SAM.gov posted in the last `days`; every open Florida state bid) and score them.

    The *_search arguments let tests pass fakes; by default the real public sources are used.
    """
    from . import ai_match, florida_mfmp, private_search, sam_gov
    if days not in WINDOWS:
        raise ValueError("days must be 1, 7 or 30")
    settings.ensure_dirs()
    run = run or RunLog("discover", label=f"Last {days} day{'s' if days > 1 else ''}")
    today = settings.today()
    since, until = sam_gov.window(days, today)
    kw = keywords()
    cfg = settings.load_yaml("tender_keywords.yaml")
    naics = list((cfg.get("naics") or {}).keys())
    skip_types = {t.lower() for t in cfg.get("sam_skip_types") or []}
    keep_fl = set(cfg.get("florida_vbs_types") or [])
    sources: list[str] = []
    with run:
        run.active_agent = "scout"
        run.emit("run_started", f"Searching opportunities posted since {since} (no LLM)", mode="discover", days=days)
        run.emit("agent_started", "Opportunity Scout started", agent="scout",
                 task=f"SAM.gov ({len(naics)} NAICS codes), Florida state bids and web search")
        found: dict[str, dict] = {}

        # 1. SAM.gov, one request per NAICS code.
        if sam_search or sam_gov.enabled():
            ok = 0
            for n, code in enumerate(naics, 1):
                run.emit("tool_called", f"SAM.gov NAICS {code}", agent="scout", tool="sam_search",
                         args={"naics": code, "from": since.isoformat()})
                try:
                    cards = (sam_search or (lambda c: sam_gov.search_naics(c, since, until)))(code)
                    ok += 1
                except Exception as e:  # noqa: BLE001
                    msg = str(e)
                    run.emit("tool_result", f"SAM.gov NAICS {code} failed: {msg[:140]}", agent="scout", tool="sam_search")
                    if "429" in msg or "limit" in msg.lower() or "403" in msg or "401" in msg:
                        run.emit("tool_result", "SAM.gov refused further requests (daily limit or key); continuing "
                                 "with the other sources", agent="scout", tool="sam_search")
                        break
                    continue
                keep = [c for c in cards if (c.get("notice_type") or "").lower() not in skip_types]
                for c in keep:
                    found.setdefault(c["id"], c)
                run.emit("tool_result", f"NAICS {code}: {len(cards)} notices, {len(keep)} open competitions",
                         agent="scout", tool="sam_search", progress=[n, len(naics)])
            if ok:
                sources.append("SAM.gov")
        else:
            run.emit("tool_result", "SAM.gov skipped: add a free SAM_API_KEY to .env (sam.gov > profile > Public API "
                     "Key) to search federal notices", agent="scout", tool="sam_search")

        # 2. Florida state bids: all open ads, details for the plausible ones.
        run.emit("tool_called", "MyFloridaMarketPlace open bids", agent="scout", tool="florida_bids", args={})
        try:
            fl = (fl_search or florida_mfmp.open_ads)()
            fl = [c for c in fl if not keep_fl or c.get("type_id") in keep_fl]
            maybe = [c for c in fl if relevance(c, kw)[0] >= 15 or "information technology" in norm(c.get("title"))]
            run.emit("tool_result", f"{len(fl)} open State of Florida bids; reading {len(maybe)} detail pages",
                     agent="scout", tool="florida_bids")
            (fl_details or florida_mfmp.details)(maybe)
            for c in fl:
                found.setdefault(c["id"], c)
            sources.append("MyFloridaMarketPlace")
        except Exception as e:  # noqa: BLE001
            run.emit("tool_result", f"Florida bids could not be read: {str(e)[:140]}", agent="scout",
                     tool="florida_bids")

        # 3. Web search for local, school, nonprofit and private RFPs.
        web: dict[str, dict] = {}
        if include_private and (web_searcher or private_search.enabled()):
            web = web_searcher(days) if web_searcher else private_search.search_all(days, run)
            run.emit("tool_result", f"Web search found {len(web)} possible local or private requests", agent="scout",
                     tool="web_search")
            sources.append("web search")
        elif include_private:
            run.emit("tool_result", "Web search skipped: add SERPER_API_KEY to .env for city, county, school and "
                     "private RFPs", agent="scout", tool="web_search")

        # 4. Score; drop closed ones; optional AI check.
        pool = {oid: c for oid, c in found.items()
                if not (c.get("closes") and date.fromisoformat(c["closes"]) < today)} | web
        for c in pool.values():
            score, words, fams, notes = relevance(c, kw)
            c.update(kw_score=score, score=score, matched_words=words, families=fams, notes=notes)
        if use_ai and (ai_rater or ai_match.available()):
            todo = [c for c in pool.values() if c["kw_score"] >= 30 or c["id"].startswith("web-")]
            todo = sorted(todo, key=lambda c: -c["kw_score"])[:120]
            rated = (ai_rater or (lambda xs: ai_match.rate(xs, run)))(todo) if todo else {}
            for oid, r in rated.items():
                c = pool[oid]
                c.update(ai_match=r["match"], ai_reason=r["reason"], score=r["match"])
                if oid.startswith("web-"):
                    c["sector"] = r["sector"] if r["sector"] in ("federal", "state", "local", "education", "private") \
                        else "other"
                    c["buyer"] = c.get("buyer") or r.get("buyer")
                    if not r["opportunity"]:
                        c["score"] = min(c["score"], 20)
            run.emit("tool_result", f"AI checked {len(rated)} of {len(todo)} candidates", agent="scout", tool="ai_match")
        elif use_ai:
            run.emit("tool_result", "AI check skipped: no model key in .env; keyword scores are used", agent="scout",
                     tool="ai_match")
        pool = {k: v for k, v in pool.items() if not k.startswith("web-") or "ai_match" in v or v["score"] >= STRONG}

        old = load_store().get("items", {})
        items: dict[str, dict] = {}
        for oid, c in pool.items():
            prev = old.get(oid, {})
            c.update(tier=tier(c["score"]), found_at=prev.get("found_at", _now_iso()),
                     days_left=(date.fromisoformat(c["closes"]) - today).days if c.get("closes") else None,
                     status=prev.get("status", "new"), run_id=prev.get("run_id"), inbox_file=prev.get("inbox_file"))
            items[oid] = c
        store = {"updated": _now_iso(), "days": days, "since": since.isoformat(), "sources": sources,
                 "total_in_window": len(items), "items": items, "ai": any("ai_match" in i for i in items.values()),
                 "sam": "SAM.gov" in sources, "private": bool(web) or (include_private and private_search.enabled())}
        save_store(store)
        counts = {t: sum(1 for i in items.values() if i["tier"] == t) for t in ("high", "medium", "low")}
        msg = (f"Checked {len(items)} open opportunities ({', '.join(sources) or 'no source reachable'}): "
               f"{counts['high']} match the company's work 70 % or more.")
        run.emit("agent_finished", msg, agent="scout", stamp=f"{counts['high'] + counts['medium']} relevant",
                 tone="ok" if counts["high"] else "warn", output={"counts": counts, "days": days, "read": len(items)})
        run.emit("run_finished", msg, status="done", counts=counts)
    return store | {"run_id": run.run_id}


def list_opportunities(include_hidden: bool = False, min_tier: str = "high", sector: str = "all") -> list[dict]:
    """Saved opportunities. Keyword-only ones are re-scored with the current keyword list."""
    order = {"high": 0, "medium": 1, "low": 2}
    kw = keywords()
    items = []
    for i in load_store().get("items", {}).values():
        if "ai_match" not in i:
            score, words, fams, notes = relevance(i, kw)
            i = i | {"score": score, "kw_score": score, "matched_words": words, "families": fams, "notes": notes}
        i = i | {"tier": tier(i["score"])}
        if sector != "all" and i.get("sector", "other") != sector:
            continue
        if (include_hidden or i.get("status") != "hidden") and order[i["tier"]] <= order[min_tier]:
            items.append(i)
    return sorted(items, key=lambda i: (order[i["tier"]], -(i.get("score") or 0), i.get("closes") or "9999"))


def set_status(oid: str, status: str, **extra: Any) -> dict:
    store = load_store()
    item = store["items"].get(oid)
    if not item:
        raise KeyError(oid)
    item["status"] = status
    item.update(extra)
    save_store(store)
    return item


def to_inbox(oid: str) -> Path:
    """Write the opportunity (plus the full notice text when available) as a file in tenders/inbox/."""
    from . import sam_gov
    from .logic import slug
    item = load_store()["items"].get(oid)
    if not item:
        raise KeyError(oid)
    if item.get("source") == "SAM.gov" and not item.get("excerpt"):
        item["excerpt"] = sam_gov.description(item.get("description_url"))
    name = f"{slug(item['id'], 50)}.md"
    contact = ", ".join(x for x in (item.get("contact_name"), item.get("contact_email"), item.get("contact_phone")) if x)
    lines = [f"# {item.get('title') or 'Opportunity'}", "",
             f"**Title:** {item.get('title') or ''}",
             f"**Buyer:** {item.get('buyer') or 'Not stated in the listing'}",
             f"**Buyer type:** {item.get('sector') or 'other'}",
             f"**Reference:** {item.get('ref') if not item['id'].startswith('web-') else 'none (web search result; confirm with the buyer)'}",
             f"**Source:** {item.get('source')}",
             f"**Source URL:** {item.get('url')}",
             f"**Notice type:** {item.get('notice_type') or 'Not stated'}",
             f"**Set-aside:** {item.get('set_aside') or 'Not stated'}",
             f"**NAICS:** {item.get('naics') or 'Not stated'}",
             f"**PSC:** {item.get('psc') or 'Not stated'}",
             f"**Published:** {item.get('published') or 'Not stated'}",
             f"**Questions due:** {item.get('questions_by') or 'Not stated'}",
             f"**Response deadline:** {item.get('closes') or 'Not stated'}",
             f"**Place of performance:** {item.get('location') or 'Not stated'}",
             f"**Contact:** {contact or 'Not stated'}",
             (f"**AI match:** {item['ai_match']}% ({item.get('ai_reason')})" if item.get("ai_match") is not None
              else f"**Keyword match:** {item.get('score')}%"), ""]
    if item.get("commodity_codes"):
        lines += ["**Commodity codes:** " + "; ".join(item["commodity_codes"]), ""]
    if item.get("documents"):
        lines += ["**Documents on the portal:** " + "; ".join(d for d in item["documents"] if d), ""]
    lines += ["This file was created from a public listing found by the opportunity search. It is a summary, "
              "not the full solicitation: download the solicitation, statement of work and every amendment from "
              "the source link before relying on it.", "",
              "## Listing text", "", (item.get("excerpt") or item.get("snippet") or "").strip(), ""]
    path = settings.INBOX / name
    path.write_text("\n".join(lines), encoding="utf-8")
    set_status(oid, "run", inbox_file=name)
    return path
