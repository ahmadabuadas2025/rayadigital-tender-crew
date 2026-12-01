"""Deterministic bid logic shared by the dry run and the crew's guardrails.

The dry run fills every schema from these functions. The live crew uses the same functions to
enforce the hard rules (memo rules, price consistency) on LLM output, and to finish any step for
which no language model is available.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, timedelta
from typing import Any

from . import settings
from .schemas import (BuyerVerification, ComplianceReport, FitReport, GoNoGoMemo, LineMatch, PriceQuote,
                      ProposalDraft, Requirement, Tender)
from .tools.company_profile import get_profile, has_fill, profile_value
from .tools.compliance import checklist
from .tools.service_search import get_service, not_offered_hits, search_services
from .tools.templates import render

PLACEHOLDER_RE = re.compile(r"\[PLACEHOLDER:[^\]]*\]")
MONEY_RE = re.compile(r"(?<![\w.,-])\d{1,3}(?:,\d{3})+(?:\.\d{2})?(?![\w,]|\.\d)|(?<![\w.,-])\d+\.\d{2}(?![\w,]|\.\d)")
SECTORS = {"federal", "state", "local", "education", "private", "other"}
PROGRAM_SET_ASIDES = ["8(a)", "8a ", "wosb", "edwosb", "women-owned", "hubzone", "sdvosb", "service-disabled",
                      "vosb", "veteran-owned", "veteran owned", "isbee", "indian"]
SMALL_SET_ASIDES = ["small business", "sba", "slbe", "sbe ", "small local business", "set-aside"]
DOD_WORDS = ["department of defense", "dept of defense", "army", "navy", "air force", "marine corps", "space force",
             "defense logistics", "dla ", "disa", "socom", "special operations", "dod", "usace", "national guard"]
FL_WORDS = ["florida", ", fl", " fl ", "fl 3", "tampa", "hillsborough", "pinellas", "pasco", "orlando", "miami",
            "jacksonville", "tallahassee", "st. petersburg", "clearwater", "sarasota", "lakeland", "macdill"]
TAMPA_BAY = ["tampa", "hillsborough", "pinellas", "pasco", "st. petersburg", "clearwater", "brandon", "macdill",
             "temple terrace", "plant city"]
NO_AWARD_TYPES = ["award notice", "justification", "intent to award", "agency decision", "single source",
                  "sole source", "sale of surplus"]
EARLY_STAGE = ["sources sought", "request for information", "rfi", "market research", "presolicitation",
               "pre-solicitation", "special notice", "industry day"]


def money(x: float | None) -> str:
    return "" if x is None else f"{x:,.2f}"


def slug(text: str, n: int = 32) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:n].strip("-") or "buyer"


def package_id(tender: Tender, on: date | None = None) -> str:
    on = on or settings.today()
    ref = tender.tender_ref or hashlib.sha1(tender.title.encode()).hexdigest()[:8]
    return f"{on:%Y%m%d}-{slug(tender.buyer_name, 24)}-{slug(ref, 40)}"


# ---------------------------------------------------------------- 1. scout (rule-based parse)
def _field(text: str, *labels: str) -> str | None:
    for label in labels:
        m = re.search(rf"^\s*\**{re.escape(label)}\**\s*:\**\s*(.+?)\s*$", text, re.I | re.M)
        if m:
            v = m.group(1).strip().strip("*").strip()
            if v and v.lower() not in ("not stated", "none", "n/a", "unknown"):
                return v
    return None


def _section_bullets(text: str, *heading_words: str) -> list[str]:
    for w in heading_words:
        m = re.search(rf"^#+[^\n]*{w}[^\n]*\n(.*?)(?=^#+ |\Z)", text, re.I | re.M | re.S)
        if m:
            items = [b.strip() for b in re.findall(r"^\s*(?:[-*]|\d+[.)])\s+(.+)$", m.group(1), re.M)]
            if items:
                return items
    return []


def _date(value: str | None, t0: date) -> date | None:
    if not value:
        return None
    m = re.search(r"in\s+(\d+)\s+days", value, re.I)
    if m:
        return t0 + timedelta(days=int(m.group(1)))
    m = re.search(r"(\d{4}-\d{2}-\d{2})", value)
    if m:
        return date.fromisoformat(m.group(1))
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", value)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    return t0 if value.lower().startswith("today") else None


def _money_value(value: str | None) -> float | None:
    if not value:
        return None
    m = re.search(r"\$?\s*([\d,]+(?:\.\d+)?)\s*(k|m|million|thousand)?", value, re.I)
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    unit = (m.group(2) or "").lower()
    return v * 1000 if unit in ("k", "thousand") else v * 1_000_000 if unit in ("m", "million") else v


def guess_sector(buyer: str, source: str = "", url: str = "") -> str:
    b = f"{buyer} {source} {url}".lower()
    if "sam.gov" in b or any(w in b for w in ("department of the", "u.s. ", "federal", "dept of", "veterans affairs")):
        return "federal"
    if any(w in b for w in ("university", "college", "school", ".edu", "academy")):
        return "education"
    if "myfloridamarketplace" in b or "state of florida" in b or "florida department" in b or "(dms)" in b:
        return "state"
    if any(w in b for w in ("city of", "county", "town of", "village of", "authority", "district", "port ")):
        return "local"
    return "private" if buyer else "other"


def parse_tender_text(text: str, source_name: str) -> Tender:
    """Simple rules for the dry run and the no-model fallback. The live Scout agent does this with an LLM."""
    t0 = settings.today()
    buyer = _field(text, "Buyer", "Agency", "Department") or "Unknown buyer"
    source = _field(text, "Source") or "inbox file"
    url = _field(text, "Source URL", "URL")
    btype = (_field(text, "Buyer type", "Sector") or "").split()[0].lower() if _field(text, "Buyer type", "Sector") else ""
    if btype not in SECTORS:
        btype = guess_sector(buyer, source, url or "")
    contact = _field(text, "Contact") or ""
    email = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", contact) or re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text)
    items = _section_bullets(text, "requirement", "scope", "tasks", "deliverables", "statement of work")
    conds = _section_bullets(text, "conditions", "instructions", "evaluation")
    return Tender(
        tender_ref=_field(text, "Reference", "Solicitation number", "Solicitation", "Notice ID"),
        title=_field(text, "Title") or source_name,
        buyer_name=buyer, buyer_type=btype, source=source, source_url=url,
        notice_type=_field(text, "Notice type", "Type"),
        set_aside=_field(text, "Set-aside", "Set aside"),
        naics_code=(re.search(r"\d{6}", _field(text, "NAICS") or "") or [None])[0] if _field(text, "NAICS") else None,
        psc_code=_field(text, "PSC", "Product service code"),
        published_date=_date(_field(text, "Published", "Posted"), t0),
        questions_deadline=_date(_field(text, "Questions due", "Questions deadline"), t0),
        submission_deadline=_date(_field(text, "Response deadline", "Submission", "Due", "Closes"), t0),
        place_of_performance=_field(text, "Place of performance", "Location"),
        estimated_value_usd=_money_value(_field(text, "Estimated value", "Budget", "Estimated budget")),
        contract_type=_field(text, "Contract type"),
        period_of_performance=_field(text, "Period of performance", "Contract duration", "Term"),
        contact_name=contact.split(",")[0].strip() if "," in contact else None,
        contact_email=email.group(0) if email else None,
        requested_items=items, raw_text_excerpt=text[:3000],
        notes=("; ".join(conds) if conds else None),
    )


def tender_conditions(tender: Tender) -> list[str]:
    return [c.strip() for c in (tender.notes or "").split(";") if c.strip() and not c.strip().startswith("Scope list")]


def blob(tender: Tender) -> str:
    return " ".join(str(x or "") for x in (tender.title, tender.buyer_name, tender.notice_type, tender.set_aside,
                                           tender.place_of_performance, tender.notes, " ".join(tender.requested_items),
                                           tender.raw_text_excerpt)).lower()


def is_florida(tender: Tender) -> bool:
    where = f" {tender.place_of_performance or ''} {tender.buyer_name} {tender.source} {tender.source_url or ''} ".lower()
    return tender.buyer_type == "state" and "florida" in where or any(w in where for w in FL_WORDS) \
        or "myfloridamarketplace" in where


def is_tampa_bay(tender: Tender) -> bool:
    where = f" {tender.place_of_performance or ''} {tender.buyer_name} ".lower()
    return any(w in where for w in TAMPA_BAY)


def is_dod(tender: Tender) -> bool:
    b = f" {tender.buyer_name} ".lower()
    return tender.buyer_type == "federal" and any(w in b for w in DOD_WORDS)


def set_aside_kind(tender: Tender) -> str:
    """'program' (needs a certification), 'small_business', or 'none'."""
    s = f" {(tender.set_aside or '').lower()} "
    if not s.strip() or "no set aside" in s or "no set-aside" in s or s.strip() in ("none", "unrestricted", "full and open"):
        return "none"
    if any(w in s for w in PROGRAM_SET_ASIDES):
        return "program"
    if any(w in s for w in SMALL_SET_ASIDES):
        return "small_business"
    return "none"


def is_early_stage(tender: Tender) -> bool:
    t = f"{tender.notice_type or ''} {tender.title}".lower()
    return any(w in t for w in EARLY_STAGE)


def is_no_award(tender: Tender) -> bool:
    t = f"{tender.notice_type or ''} {tender.title}".lower()
    return any(w in t for w in NO_AWARD_TYPES)


# ---------------------------------------------------------------- 3. capability matcher
def match_line(item: str, tender: Tender) -> LineMatch:
    hits = search_services(item, top_k=3)
    best = hits[0] if hits else None
    outside = not_offered_hits(item)
    if not best or best["score"] < 45:
        return LineMatch(requested_item=item, match_level="none", match_score=best["score"] if best else 0,
                         delivery="teaming_partner" if outside else "none",
                         gaps=["Not in the company's services" + (f" ({', '.join(outside)})" if outside else "")
                               + ": needs a teaming partner or a no-bid on this part"])
    s = get_service(best["id"])
    gaps: list[str] = []
    delivery = s.get("delivery", "in_house")
    if outside:
        gaps.append(f"Part of the requirement is outside the company's services ({', '.join(outside)}): teaming partner")
        delivery = "teaming_partner"
    if delivery == "bench":
        gaps.append("Delivered by a bench expert: a signed letter of commitment is needed")
    low = item.lower()
    if any(w in low for w in ("clearance", "top secret", "ts/sci", "public trust")):
        gaps.append("Requires cleared personnel")
    if any(w in low for w in ("24/7", "24x7", "on-site", "onsite")) and not is_tampa_bay(tender):
        gaps.append("On-site or 24/7 coverage outside Tampa Bay: confirm staffing")
    level = "full" if best["score"] >= 70 and not gaps else "partial"
    approach = f"{s['brand']} {s['name']}: {s['description']}"
    return LineMatch(requested_item=item, service_id=s["id"], service_name=s["name"], match_level=level,
                     match_score=best["score"], delivery=delivery, gaps=gaps, approach=approach)


def fit_report(tender: Tender) -> FitReport:
    lines = [match_line(i, tender) for i in tender.requested_items]
    n = len(lines) or 1
    full = sum(l.match_level == "full" for l in lines)
    partial = sum(l.match_level == "partial" for l in lines)
    weighted = (full + 0.6 * partial) / n
    overall = "strong" if weighted >= 0.75 else "moderate" if weighted >= 0.45 else "weak"
    questions = []
    for l in lines:
        if l.delivery == "bench":
            questions.append(f"{l.service_id}: confirm the bench expert's availability and get a letter of commitment")
        if l.delivery == "teaming_partner":
            questions.append(f"Who is our teaming partner for '{l.requested_item[:80]}'?")
        if l.match_level == "none" and l.delivery == "none":
            questions.append(f"Can we deliver '{l.requested_item[:80]}' at all, or should this part be excluded?")
    if not tender.requested_items or tender.notes and "title only" in tender.notes:
        questions.append("Read the full solicitation (statement of work) to list every requirement")
    return FitReport(tender_ref=tender.tender_ref, lines=lines, coverage_percent=round(100 * (full + partial) / n, 1),
                     overall_fit=overall, questions_for_team=list(dict.fromkeys(questions)))


# ---------------------------------------------------------------- 4. compliance
def choose_route(tender: Tender, fit: FitReport | None = None) -> tuple[str, str]:
    text = blob(tender)
    if is_no_award(tender):
        return "NOT_ELIGIBLE", ("This notice is an award, decision or sole-source justification, not an open "
                                "competition. Track the buyer and the winner for future work instead.")
    if any(w in text for w in ("top secret", "ts/sci", "secret clearance", "facility clearance", "dd 254", "dd-254")):
        return "SUBCONTRACTOR", ("The work needs cleared staff or a facility clearance, which the company does not "
                                 "have. Offer uncleared support to a cleared prime. [VERIFY]")
    kind = set_aside_kind(tender)
    if kind == "program":
        return "SUBCONTRACTOR", (f"Set-aside '{tender.set_aside}' needs a certification the company does not hold. "
                                 "Team as a subcontractor under a certified prime (the prime must perform at least "
                                 "half of the work). [VERIFY]")
    big = float(settings.pricing_rules().get("route", {}).get("max_prime_value_usd", 1_500_000))
    if tender.estimated_value_usd and tender.estimated_value_usd > big and not is_early_stage(tender):
        return "SUBCONTRACTOR", (f"Estimated value ${tender.estimated_value_usd:,.0f} is large for a new firm with no "
                                 "past performance; evaluators weigh capacity and references. Subcontract to a prime "
                                 "and build a record. [VERIFY]")
    if is_early_stage(tender):
        return "PRIME", ("Sources Sought / RFI: no award is made now. Answer as a prime with a capability "
                         "statement so the agency counts us as a capable small business (this is how set-asides "
                         "are created).")
    if fit and any(l.delivery == "teaming_partner" for l in fit.lines):
        why = "Part of the scope is outside the company's services, so a teaming partner covers it."
        if kind == "small_business":
            why += " On a small business set-aside the company must keep at least half of the work (FAR 52.219-14)."
        return "PRIME_WITH_SUB", why
    if kind == "small_business":
        return "PRIME", "Small business set-aside: the company qualifies as small under the IT NAICS size standards."
    return "PRIME", "Open competition within the company's services and size."


def set_aside_text(tender: Tender) -> str:
    kind = set_aside_kind(tender)
    if kind == "small_business":
        return (f"Eligible: '{tender.set_aside}' is a small business set-aside and the company is small under every IT "
                f"NAICS size standard ($0 receipts, 0 employees). Requires active SAM registration with the size "
                f"representation for NAICS {tender.naics_code or 'of the solicitation'}.")
    if kind == "program":
        return (f"Not eligible as prime: '{tender.set_aside}' needs an SBA/VA certification the company does not hold. "
                f"Subcontracting to a certified prime is possible.")
    if tender.buyer_type in ("local", "education") and is_florida(tender):
        return ("No set-aside stated. Ask whether the buyer has a local small business program (Tampa SLBE, "
                "Hillsborough SBE); local certification can add preference points.")
    return "No set-aside: open competition (full and open, or a non-government buyer)."


def past_performance_strategy(tender: Tender, route: str) -> str:
    base = ("The company has no past performance (formed November 2022, no contracts yet). Never cite website "
            "portfolio items as past performance. ")
    if route == "SUBCONTRACTOR":
        return base + ("As a subcontractor the prime's past performance carries the bid; this contract becomes the "
                       "company's first reference. Ask the prime for a CPARS-style reference letter at the end.")
    if tender.buyer_type == "federal":
        return base + ("Ask for a neutral rating under FAR 15.305(a)(2)(iv) (or FAR 13.106 for simplified "
                       "acquisitions), show key personnel experience (13 years at Citi, J&J, TATA), and add a "
                       "teaming partner's past performance where the solicitation allows it.")
    return base + ("Offer key personnel experience and, if references are required, a teaming partner or "
                   "client references from the founders' prior work (with permission). Consider a small pilot "
                   "or a capped first phase to lower the buyer's risk.")


def _requirement_status(r: dict) -> str:
    key = r.get("profile_key")
    if not key:
        return "unknown"
    v = profile_value(key)
    if v is None or (isinstance(v, str) and ("[FILL" in v or "[VERIFY" in v)) or v in ("", [], {}):
        return "unknown"
    met = [str(m).lower() for m in r.get("met_values") or []]
    if met:
        return "met" if str(v).lower() in met else "not_met"
    return "met"


def compliance_report(tender: Tender, fit: FitReport) -> ComplianceReport:
    route, why = choose_route(tender, fit)
    kind = set_aside_kind(tender)
    rules = checklist(tender.buyer_type, route if route != "NOT_ELIGIBLE" else "PRIME", florida=is_florida(tender),
                      set_aside_program=kind == "program", small_business_set_aside=kind == "small_business",
                      dod=is_dod(tender), text=blob(tender))
    reqs: list[Requirement] = []
    for r in rules:
        if not r["applies"]:
            reqs.append(Requirement(rule_id=r["rule_id"], description=r["title"], applies=False,
                                    status="not_applicable", owner=r["owner"], blocking=r["blocking"]))
            continue
        status = _requirement_status(r)
        if r["rule_id"] == "US-05":
            status = "not_met"
        if r["rule_id"] == "US-08":
            status = "not_met" if not (get_profile()["company"].get("past_performance")) else "unknown"
        action = None if status == "met" else f"Provide: {r['evidence_needed']}"
        if r["verify"] and action:
            action += " [VERIFY]"
        reqs.append(Requirement(rule_id=r["rule_id"], description=r["title"], applies=True, status=status,
                                action_needed=action, owner=r["owner"], blocking=r["blocking"]))
    for i, cond in enumerate(tender_conditions(tender), 1):
        reqs.append(Requirement(rule_id=f"TENDER-{i}", description=cond, applies=True, status="unknown",
                                action_needed=f"Confirm we can meet: {cond}", owner="COMPANY",
                                blocking=bool(re.search(r"bond|clearance|license|certif", cond, re.I))))
    blocking = [f"{r.rule_id}: {r.description}" for r in reqs if r.applies and r.blocking and r.status == "not_met"]
    docs = list(dict.fromkeys(r["evidence_needed"] for r in rules if r["applies"] and r.get("evidence_needed")))
    return ComplianceReport(tender_ref=tender.tender_ref, bidder_route=route, route_reason=why, requirements=reqs,
                            blocking_issues=blocking, documents_to_prepare=docs,
                            set_aside_eligibility=set_aside_text(tender),
                            past_performance_strategy=past_performance_strategy(tender, route))


# ---------------------------------------------------------------- 5. pricing inputs
SMALL_BUYER_PACKAGES = {"RD-WEB": "RD-PKG-WEB", "RD-AIVOICE": "RD-PKG-AI", "RD-HOST": "RD-PKG-WEB"}


def pricing_inputs(tender: Tender, fit: FitReport, compliance: ComplianceReport) -> dict[str, Any]:
    lines: list[dict] = []
    services = list(dict.fromkeys(l.service_id for l in fit.lines if l.service_id))
    use_packages = tender.buyer_type == "private" and services and all(s in SMALL_BUYER_PACKAGES for s in services)
    if use_packages:
        for pkg in dict.fromkeys(SMALL_BUYER_PACKAGES[s] for s in services):
            lines.append({"service_id": next(s for s in services if SMALL_BUYER_PACKAGES[s] == pkg),
                          "package_id": pkg, "months": 12})
    else:
        for sid in services:
            s = get_service(sid)
            for st in s.get("default_staffing") or []:
                months = 12 if s.get("unit") == "month" else 1
                lines.append({"service_id": sid, "labor_category": st["labor_category"], "hours": st["hours"] * months,
                              "description": f"{s['name']}: {st['labor_category']}"})
    tampa = is_tampa_bay(tender)
    fl = is_florida(tender)
    remote = "remote" in (tender.place_of_performance or "").lower()
    trips = 0 if (tampa or remote) else 1 if fl else 2
    hosting = 12 if any(s in ("RD-WEB", "AD-SW", "RD-AIVOICE") for s in services) and not use_packages else 0
    return {"lines": lines, "trips": trips, "local_trips": 4 if tampa else 0, "hosting_months": hosting,
            "sector": tender.buyer_type, "route": compliance.bidder_route, "tender_ref": tender.tender_ref}


# ---------------------------------------------------------------- 6. proposal
def _ph(value: Any, label: str) -> str:
    if value is None or value == "" or has_fill(str(value)) or value == []:
        return f"[PLACEHOLDER: {label}]"
    return str(value)


def route_text(route: str) -> str:
    return {"PRIME": "Prime contractor",
            "PRIME_WITH_SUB": "Prime contractor with a teaming partner for part of the scope",
            "SUBCONTRACTOR": "Subcontractor to a prime contractor",
            "NOT_ELIGIBLE": "Not eligible to bid"}[route]


def _company() -> dict:
    return get_profile()["company"]


def _ids(federal: bool) -> tuple[str, str]:
    reg = _company().get("registrations") or {}
    if federal:
        return _ph(reg.get("uei"), "UEI from SAM.gov"), _ph(reg.get("cage_code"), "CAGE code from SAM.gov")
    uei = reg.get("uei")
    return (uei if uei and not has_fill(uei) else "not required"), (
        reg.get("cage_code") if reg.get("cage_code") and not has_fill(reg.get("cage_code")) else "not required")


def financial_md(tender: Tender, quote: PriceQuote, banner: str = "") -> str:
    rows = []
    for i, l in enumerate(quote.lines, 1):
        unit = money(l.unit_price_usd) if l.status == "priced" else "[PLACEHOLDER: rate needed]"
        tot = money(l.line_total_usd) if l.status == "priced" else "[PLACEHOLDER: rate needed]"
        what = l.labor_category or {"month": "per month", "each": "one time"}.get(l.unit, l.unit)
        qty = f"{l.quantity:g} {'h' if l.unit == 'hour' else 'mo' if l.unit == 'month' else ''}".strip()
        rows.append(f"| {i} | {l.description} | {what} | {qty} | {unit} | {tot} |")
    basis = ("Firm-fixed price built from fully burdened hourly rates for the labor shown"
             if any(l.unit == "hour" for l in quote.lines) else "Fixed monthly subscription at published list prices")
    if is_early_stage(tender):
        banner = (banner + "\n\n" if banner else "") + (
            "> **Internal rough order of magnitude only.** Sources Sought and RFI notices normally ask for no "
            "price. Do not send this page unless the notice asks for pricing.")
    return render("financial_proposal", {
        "sample_banner": banner, "tender_title": tender.title, "tender_ref": tender.tender_ref,
        "price_rows": "\n".join(rows), "odc_usd": money(quote.odc_usd),
        "total_usd": money(quote.total_usd) or "[PLACEHOLDER: needs every labor rate]",
        "pricing_basis": basis, "validity_days": 90,
        "payment_terms": "Monthly invoicing for work performed (or per milestone); net 30 (buyer's terms prevail).",
        "place_of_performance": tender.place_of_performance or "Remote, with on-site meetings as needed",
        "exclusions": "Third-party software licences and hardware not listed, buyer staff time, and any work not "
                      "described in the statement of work.",
    })


def _key_people_md() -> str:
    out = []
    for p in _company().get("key_personnel") or []:
        note = "" if p.get("commitment") in ("owner", "owner team") else " · letter of commitment [PLACEHOLDER: signed letter of commitment]"
        out.append(f"- **{p['name']}**, {p['role']} ({p['years']} years): {p['summary']}{note}")
    return "\n".join(out)


def past_performance_md(tender: Tender, compliance: ComplianceReport) -> str:
    c = _company()
    pp = c.get("past_performance") or []
    if pp:
        return "\n".join(f"- {x}" for x in pp)
    text = (f"{c['legal_name']} was formed in Florida in November 2022 and has not yet performed a government or "
            f"commercial contract, so it has no past performance record.")
    if tender.buyer_type == "federal":
        text += (" In accordance with FAR 15.305(a)(2)(iv), an offeror without a record of relevant past performance "
                 "may not be evaluated favorably or unfavorably; we ask for a neutral rating.")
    text += ("\n\n**Relevant experience of key personnel**\n\n" + _key_people_md())
    if compliance.bidder_route == "PRIME_WITH_SUB":
        text += "\n\n**Teaming partner past performance:** [PLACEHOLDER: partner contracts, with the partner's consent]"
    if any(r.rule_id == "US-08" and r.applies for r in compliance.requirements):
        text += "\n\n**References required by the solicitation:** [PLACEHOLDER: references that meet the minimum]"
    return text


def capability_statement(tender: Tender, fit: FitReport, banner: str = "") -> str:
    c = _company()
    federal = tender.buyer_type == "federal"
    uei, cage = _ids(federal)
    rel = []
    for l in fit.lines:
        if l.service_id:
            s = get_service(l.service_id)
            rel.append(f"- **{s['name']}**: {s['description']}")
    certs = c.get("certifications_held") or []
    return render("capability_statement", {
        "sample_banner": banner, "bidder_legal_name": c["legal_name"], "buyer_name": tender.buyer_name,
        "tender_ref": tender.tender_ref or "capability statement",
        "core_competencies": "\n".join(f"- {x}" for x in c.get("core_capabilities") or []),
        "relevant_services": "\n".join(dict.fromkeys(rel)) or "- See core competencies",
        "differentiators": "\n".join(f"- {x}" for x in c.get("differentiators") or []),
        "key_people": _key_people_md(),
        "past_performance": "New firm: no contracts yet. Key personnel experience is listed above.",
        "bidder_address": c["principal_address"], "uei": uei, "cage_code": cage,
        "naics_list": ", ".join((c.get("codes") or {}).get("naics") or []),
        "certifications": ", ".join(certs) if certs else "Small business (self-certified); local certifications pending",
        "contact_name": c["contact_name"], "contact_email": c["contact_email"], "contact_phone": c["contact_phone"],
        "website": c["website"],
    })


def proposal_draft(tender: Tender, fit: FitReport, compliance: ComplianceReport, quote: PriceQuote,
                   sample: bool = False) -> ProposalDraft:
    c = _company()
    banner = settings.SAMPLE_BANNER if sample else ""
    federal = tender.buyer_type == "federal"
    uei, cage = _ids(federal)
    kind = set_aside_kind(tender)
    cover = render("cover_letter", {
        "sample_banner": banner, "bidder_legal_name": c["legal_name"], "bidder_address": c["principal_address"],
        "uei": uei, "cage_code": cage, "date": settings.today().isoformat(), "buyer_name": tender.buyer_name,
        "buyer_address": _ph(None, "buyer address from the solicitation"),
        "tender_ref": tender.tender_ref or "[PLACEHOLDER: solicitation number]", "tender_title": tender.title,
        "bidder_route_text": route_text(compliance.bidder_route), "naics_code": tender.naics_code or c["codes"]["naics_primary"],
        "set_aside_text": (f"(responding under the {tender.set_aside})" if kind == "small_business" else ""),
        "validity_days": 90, "submission_deadline": tender.submission_deadline or "[PLACEHOLDER: response deadline]",
        "amendments": "[PLACEHOLDER: amendment numbers, or 'none issued']",
        "contact_name": c["contact_name"], "contact_title": c["contact_title"], "contact_email": c["contact_email"],
        "contact_phone": c["contact_phone"], "signatory_name": c["signatory_name"], "signatory_title": c["signatory_title"],
    })
    sol, dev = [], []
    for i, l in enumerate(fit.lines, 1):
        if l.service_id:
            s = get_service(l.service_id)
            sol.append(f"### 3.{i} {l.requested_item}\n- **Our service:** {s['name']} ({s['brand']})\n"
                       f"- **Approach:** {s['description']}\n- **Delivered by:** "
                       f"{ {'in_house': 'our core team', 'bench': 'our bench expert', 'teaming_partner': 'our teaming partner'}.get(l.delivery, 'our team') }\n"
                       f"- **Fit:** {l.match_level} (score {l.match_score}/100)")
            dev += [f"- **{s['id']}:** {g}" for g in l.gaps]
        else:
            sol.append(f"### 3.{i} {l.requested_item}\n- **Not offered by our team.** "
                       f"[PLACEHOLDER: teaming partner for this part, or state it is excluded]")
    staff = {}
    for pl in quote.lines:
        if pl.labor_category:
            staff[pl.labor_category] = staff.get(pl.labor_category, 0) + pl.quantity
    staffing = "\n".join(f"| {k} | {v:g} |" for k, v in staff.items())
    staffing_md = ("| Labor category | Hours |\n|---|---|\n" + staffing + "\n\n" if staffing else "") + \
        "**Named key personnel**\n\n" + _key_people_md()
    weeks = max(4, round((quote.total_hours or 160) / 80))
    tech = render("technical_proposal", {
        "sample_banner": banner, "tender_title": tender.title, "tender_ref": tender.tender_ref,
        "buyer_name": tender.buyer_name, "bidder_legal_name": c["legal_name"],
        "company_overview": (f"{c['legal_name']} (brand Raya Digital) is a Florida LLC based in Tampa, Hillsborough "
                             f"County, formed in {c['formed'][:4]}. It delivers websites and AI-powered customer "
                             f"communication for small organizations, and data engineering, analytics, AI and cloud "
                             f"solutions for larger ones. The founder and technical lead, Ahmad Abuadas, brings 13 years "
                             f"of IT and data engineering at Citi, Johnson & Johnson and the TATA Group. Role on this "
                             f"opportunity: {route_text(compliance.bidder_route).lower()}."),
        "understanding": (f"{tender.buyer_name} needs: {tender.title}. We identified {len(tender.requested_items)} "
                          f"requirement(s); place of performance {tender.place_of_performance or 'to be confirmed'}; "
                          f"period of performance {tender.period_of_performance or '[PLACEHOLDER: period of performance]'}. "
                          f"Conditions noted: {tender.notes or 'see the solicitation'}."),
        "solution_per_line": "\n\n".join(sol),
        "deviations": "\n".join(dev) or "None.",
        "management_plan": (f"A single accountable project manager ({c['contact_name']}) runs the work in two-week "
                            f"sprints with a status report and demo at the end of each sprint. Indicative schedule: "
                            f"about {weeks} weeks: discovery and requirements (weeks 1-2), build and test, buyer "
                            f"acceptance, then go-live and handover. Risks, issues and changes are tracked in a shared "
                            f"log reviewed with the buyer every sprint."),
        "staffing_plan": staffing_md,
        "quality_plan": ("Peer code review and automated tests on every change; a test and acceptance plan agreed "
                         "with the buyer; least-privilege access, MFA and encrypted storage for buyer data; "
                         "deliverables built to WCAG 2.1 AA where they are web-facing" +
                         (" and Section 508" if federal else "") + "."),
        "past_performance": past_performance_md(tender, compliance),
        "support_plan": ("Knowledge transfer sessions and written runbooks at handover, all source code and "
                         "documentation delivered to the buyer, and a warranty period for defects "
                         "[PLACEHOLDER: warranty length the buyer requires]."),
        "appendices": "{{appendices_list}}",
    })
    attachments = ["Capability statement", "Key personnel resumes", "Letters of commitment for bench personnel"]
    if federal:
        attachments += ["SAM.gov registration (UEI, CAGE) and reps and certs",
                        "Signed solicitation cover form (SF-1449/SF-33 or the buyer's form) and amendment acknowledgments"]
    if tender.buyer_type in ("state", "local", "education") and is_florida(tender):
        attachments += ["Florida forms: public entity crimes, scrutinized companies, drug-free workplace, E-Verify affidavit",
                        "Certificate of insurance", "W-9 and local business tax receipt"]
    if compliance.bidder_route in ("PRIME_WITH_SUB", "SUBCONTRACTOR"):
        attachments.append("Signed teaming agreement")
    tech = tech.replace("{{appendices_list}}", "\n".join(f"- {a}" for a in attachments))
    fin = financial_md(tender, quote, banner)
    mrows = []
    for i, l in enumerate(fit.lines, 1):
        resp = {"full": "Comply", "partial": "Comply with notes", "none": "Exception"}[l.match_level]
        mrows.append(f"| {i} | {l.requested_item} | {resp} | {'; '.join(l.gaps) or 'Meets the requirement'} | "
                     f"Technical proposal 3.{i} |")
    n0 = len(mrows)
    applicable = [r for r in compliance.requirements if r.applies]
    for j, r in enumerate(applicable, 1):
        resp = {"met": "Comply", "not_met": "Not yet", "unknown": "To confirm"}.get(r.status, "To confirm")
        mrows.append(f"| {n0 + j} | {r.rule_id}: {r.description} | {resp} | {r.action_needed or 'In place'} | "
                     f"Attachments |")
    matrix = render("compliance_matrix", {"sample_banner": banner, "tender_title": tender.title,
                                          "tender_ref": tender.tender_ref, "matrix_rows": "\n".join(mrows)})
    cap = capability_statement(tender, fit, banner)
    parts = [cover, tech, fin, matrix, cap]
    placeholders = sorted(set(m for p in parts for m in PLACEHOLDER_RE.findall(p)))
    return ProposalDraft(tender_ref=tender.tender_ref, cover_letter_md=cover, technical_proposal_md=tech,
                         financial_proposal_md=fin, compliance_matrix_md=matrix, capability_statement_md=cap,
                         placeholders=placeholders, attachments_needed=attachments)


# ---------------------------------------------------------------- 7. review
def check_financial_numbers(md: str, quote: PriceQuote) -> list[str]:
    """Every money-formatted number in the price proposal must exist in the PriceQuote."""
    allowed = set()
    for v in [quote.odc_usd, quote.labor_total_usd, quote.total_usd, quote.total_cost_usd, quote.gross_margin_usd,
              quote.total_hours]:
        if v is not None:
            allowed.add(round(float(v), 2))
    for l in quote.lines:
        for v in (l.unit_price_usd, l.line_total_usd, l.direct_rate_usd, l.quantity):
            if v is not None:
                allowed.add(round(float(v), 2))
    for text in quote.assumptions + quote.market_check:
        for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
            try:
                allowed.add(round(float(n.replace(",", "")), 2))
            except ValueError:
                pass
    errors = []
    for m in MONEY_RE.findall(md):
        val = round(float(m.replace(",", "")), 2)
        if val not in allowed:
            errors.append(f"Price proposal shows {m}, which is not in the PriceQuote")
    return errors


def scorecard(verification: BuyerVerification, fit: FitReport, compliance: ComplianceReport, quote: PriceQuote,
              tender: Tender) -> dict[str, int]:
    w = settings.pricing_rules()["scoring"]["weights"]
    lab = settings.pricing_rules()["labor"]
    trust = {"verified": 1.0, "likely": 0.75, "unverified": 0.4, "suspicious": 0.0}[verification.trust_level]
    n = len(fit.lines) or 1
    fitv = (sum(l.match_level == "full" for l in fit.lines) + 0.6 * sum(l.match_level == "partial" for l in fit.lines)) / n
    elig = {"PRIME": 1.0, "PRIME_WITH_SUB": 0.8, "SUBCONTRACTOR": 0.6, "NOT_ELIGIBLE": 0.0}[compliance.bidder_route]
    if compliance.blocking_issues:
        elig *= 0.75
    m = quote.gross_margin_percent
    fee_share = float(lab["fee_percent"]) / (100 + float(lab["fee_percent"])) * 100  # fee as % of price
    if m is None:
        marg = 0.0
    elif m >= fee_share * 0.9:
        marg = 1.0
    elif m >= float(lab["min_fee_percent"]):
        marg = 0.65
    else:
        marg = 0.25
    if quote.market_check and any("above the 75th" in x for x in quote.market_check):
        marg *= 0.8
    days = (tender.submission_deadline - settings.today()).days if tender.submission_deadline else -1
    tl = 1.0 if days >= 21 else 0.75 if days >= 14 else 0.45 if days >= settings.min_days_to_prepare() else 0.0
    return {"buyer_trust": round(w["buyer_trust"] * trust), "service_fit": round(w["service_fit"] * fitv),
            "eligibility": round(w["eligibility"] * elig), "margin": round(w["margin"] * marg),
            "timeline": round(w["timeline"] * tl)}


def apply_memo_rules(memo: GoNoGoMemo, verification: BuyerVerification, compliance: ComplianceReport,
                     quote: PriceQuote) -> GoNoGoMemo:
    """Hard rules. Applied to LLM output too."""
    rec, reasons = memo.recommendation, list(memo.reasons)
    min_go = settings.pricing_rules()["scoring"]["min_go_score"]
    memo.score = sum(memo.scorecard.values())
    if verification.trust_level == "suspicious":
        rec = "NO_GO"; reasons.append("Rule: suspicious buyer -> NO_GO")
    if compliance.bidder_route == "NOT_ELIGIBLE":
        rec = "NO_GO"; reasons.append("Rule: not an open competition or not eligible -> NO_GO")
    if memo.score < min_go:
        rec = "NO_GO"; reasons.append(f"Rule: score {memo.score} < {min_go} -> NO_GO")
    if rec == "GO" and not quote.complete:
        rec = "GO_WITH_CONDITIONS"; reasons.append("Rule: a labor rate is missing -> at best GO_WITH_CONDITIONS")
    if rec == "GO" and not quote.rates_verified:
        rec = "GO_WITH_CONDITIONS"; reasons.append("Rule: estimated labor rates not yet confirmed -> at best GO_WITH_CONDITIONS")
    if rec == "GO" and (memo.conditions or memo.consistency_errors or compliance.blocking_issues):
        rec = "GO_WITH_CONDITIONS"
    memo.recommendation = rec
    memo.reasons = list(dict.fromkeys(reasons))
    return memo


def review_memo(tender: Tender, verification: BuyerVerification, fit: FitReport, compliance: ComplianceReport,
                quote: PriceQuote, proposal: ProposalDraft) -> GoNoGoMemo:
    sc = scorecard(verification, fit, compliance, quote, tender)
    errors = check_financial_numbers(proposal.financial_proposal_md, quote)
    priced = {l.service_id for l in quote.lines}
    for l in fit.lines:
        if l.service_id and l.service_id not in priced:
            errors.append(f"{l.service_id} matched but not priced")
    reasons = [f"Buyer trust: {verification.trust_level} ({verification.recommendation})",
               f"Service fit: {fit.overall_fit}, coverage {fit.coverage_percent}%",
               f"Route: {compliance.bidder_route} ({compliance.route_reason[:140]})",
               (f"Price {money(quote.total_usd)} USD, margin {quote.gross_margin_percent}%" if quote.complete
                else f"Quote incomplete: {len(quote.missing_costs)} labor rate(s) missing")]
    reasons += [f"Market: {m}" for m in quote.market_check[:3]]
    conditions = [f"Resolve blocking issue {b}" for b in compliance.blocking_issues]
    conditions += [f"Add a rate for {m}" for m in quote.missing_costs]
    if not quote.rates_verified:
        conditions.append("Confirm the estimated labor rates in knowledge/labor_rates.csv (set verified=yes)")
    if proposal.placeholders:
        conditions.append(f"Fill {len(proposal.placeholders)} placeholder(s) in the drafts")
    if any(r.applies and r.status == "unknown" and r.blocking for r in compliance.requirements):
        conditions.append("Confirm every blocking requirement marked unknown in the compliance report")
    if compliance.bidder_route in ("PRIME_WITH_SUB", "SUBCONTRACTOR"):
        conditions.append("Sign a teaming agreement with the " +
                          ("prime contractor" if compliance.bidder_route == "SUBCONTRACTOR" else "teaming partner"))
    days = (tender.submission_deadline - settings.today()).days if tender.submission_deadline else None
    deadline = (f"Response deadline {tender.submission_deadline} ({days} days from today)." if days is not None
                else "Response deadline not found.")
    if tender.questions_deadline:
        deadline += f" Questions due {tender.questions_deadline}."
    steps = []
    reg = (_company().get("registrations") or {})
    if tender.buyer_type == "federal" and str(reg.get("sam_status", "")).lower() != "active":
        steps.append("Register (or finish registering) ADAM Data Services, LLC on SAM.gov: free, takes 2-4 weeks")
    if tender.buyer_type == "state" and str(reg.get("mfmp_vendor", "")).lower() != "yes":
        steps.append("Register as a vendor in MyFloridaMarketPlace")
    steps.append("Download the full solicitation and every amendment from the source link and read the "
                 "instructions to offerors and evaluation criteria")
    if compliance.bidder_route == "SUBCONTRACTOR":
        steps.append("Find the likely primes (Partners tab, SBA SubNet) and send them the capability statement")
    elif is_early_stage(tender):
        steps.append("Email the capability statement and answers to the notice's questions to the contact before "
                     "the deadline")
    if tender.questions_deadline:
        steps.append(f"Send clarification questions before {tender.questions_deadline}")
    steps += ["Confirm labor rates and hours with the team", "Fill the placeholders, then approve this package"]
    if tender.submission_deadline:
        steps.append(f"A person submits the response by hand before {tender.submission_deadline}")
    memo = GoNoGoMemo(tender_ref=tender.tender_ref, recommendation="GO", score=sum(sc.values()), scorecard=sc,
                      reasons=reasons, conditions=conditions,
                      open_questions=fit.questions_for_team + quote.missing_costs, consistency_errors=errors,
                      deadline_summary=deadline, next_human_steps=steps)
    return apply_memo_rules(memo, verification, compliance, quote)


def memo_md(tender: Tender, memo: GoNoGoMemo, sample: bool = False) -> str:
    bullets = lambda xs: "\n".join(f"- {x}" for x in xs) or "- None"  # noqa: E731
    return render("go_no_go_memo", {
        "sample_banner": settings.SAMPLE_BANNER if sample else "", "tender_title": tender.title,
        "tender_ref": tender.tender_ref, "buyer_name": tender.buyer_name, "date": settings.today().isoformat(),
        "recommendation": memo.recommendation.replace("_", " "), "score": memo.score,
        "scorecard_rows": "\n".join(f"| {k.replace('_', ' ').capitalize()} | {v} |" for k, v in memo.scorecard.items()),
        "reasons": bullets(memo.reasons), "conditions": bullets(memo.conditions),
        "consistency_errors": bullets(memo.consistency_errors), "open_questions": bullets(memo.open_questions),
        "deadline_summary": memo.deadline_summary, "next_human_steps": bullets(memo.next_human_steps),
    })
