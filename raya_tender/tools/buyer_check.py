"""BuyerVerificationTool: deterministic buyer and solicitation checks (no network)."""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from crewai.tools import BaseTool
from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from .. import settings
from ._base import logged_call, to_text


def _cfg() -> dict:
    return settings.load_yaml("us_buyers.yaml")


def _buyers() -> list[dict]:
    return _cfg()["buyers"]


def _flags() -> dict:
    return settings.load_yaml("buyer_red_flags.yaml")


def _domain_of(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    if "@" in v:
        return v.split("@", 1)[1].strip(" >)")
    m = re.match(r"^(?:https?://)?([^/:?#]+)", v)
    host = m.group(1) if m else v
    return host[4:] if host.startswith("www.") else host


NEGATION = re.compile(r"\b(no|not|never|without|free of|zero|nor)\b[^.;:\n]{0,25}$")


def _mentions(low_text: str, pattern: str) -> bool:
    """True if the pattern appears in a sentence that is not negated ('no registration fee' does not count)."""
    start = 0
    while (i := low_text.find(pattern, start)) != -1:
        if not NEGATION.search(low_text[max(0, i - 40):i]):
            return True
        start = i + len(pattern)
    return False


def _domain_matches(domain: str, official: str) -> bool:
    return domain == official or domain.endswith("." + official)


def is_official_domain(domain: str | None) -> bool:
    """A .gov/.mil/.edu/.us domain, or a known buyer's official domain."""
    if not domain:
        return False
    cfg = _cfg()
    if any(domain.endswith(s) for s in cfg.get("official_suffixes", [])):
        return True
    return any(_domain_matches(domain, d) for b in _buyers() for d in b["official_domains"])


def is_platform(domain: str | None) -> bool:
    return bool(domain) and any(_domain_matches(domain, d) for d in _cfg().get("procurement_platforms", []))


def match_buyer(name: str) -> tuple[dict | None, int]:
    best, best_score = None, 0
    low = (name or "").lower()
    for b in _buyers():
        for n in [b["name"]] + list(b.get("aliases") or []):
            n = n.lower()
            s = fuzz.token_set_ratio(low, n)
            if len(n) >= 4 and n in low:
                s = max(s, 92)
            if s > best_score:
                best, best_score = b, s
    return (best, best_score) if best_score >= 85 else (None, best_score)


def _lookalike(domain: str) -> str | None:
    """Return the official domain a lookalike imitates (e.g. sam-gov.com -> sam.gov)."""
    if is_official_domain(domain) or is_platform(domain):
        return None
    flat = lambda d: re.sub(r"[^a-z0-9]", "", d)  # noqa: E731
    officials = [d for b in _buyers() for d in b["official_domains"]] + _cfg().get("official_sources", [])
    for off in officials:
        if flat(domain) == flat(off):        # sam-gov.com vs sam.gov, my-florida.com vs myflorida.com
            return off
        stem = off.split(".")[0]
        label = re.split(r"[.\-]", domain)
        # tampa-gov.net, sam-registration-gov.com: a buyer's name plus a government-sounding word
        if len(stem) >= 3 and stem in label and re.search(r"gov|city|county|procure|bid|vendor|registr|state", domain):
            return off
    if re.search(r"(^|[.\-])(gov|mil)([.\-]|$)", domain):  # gov-procurement.com, usa-gov.org
        return ".gov"
    return None


def verify_buyer(buyer_name: str, contact_email: str | None = None, url: str | None = None,
                 tender_ref: str | None = None, deadline: str | date | None = None,
                 text: str | None = None, source: str | None = None) -> dict[str, Any]:
    cfg = _flags()
    sev = {f["id"]: f["severity"] for f in cfg["flags"]}
    titles = {f["id"]: f["title"] for f in cfg["flags"]}
    flags: list[tuple[str, str]] = []
    evidence: list[str] = []

    known, score = match_buyer(buyer_name)
    official = known["official_domains"][0] if known else None
    if known:
        evidence.append(f"Buyer name matches known buyer '{known['name']}' ({known['id']}, score {score})")

    email_domain = _domain_of(contact_email)
    contact_ok: bool | None = None
    if email_domain:
        if email_domain in cfg["free_email_domains"]:
            contact_ok = False
            flags.append(("RF-01", f"contact {contact_email} uses free email domain {email_domain}"))
        else:
            look = _lookalike(email_domain)
            if look:
                contact_ok = False
                flags.append(("RF-04", f"contact domain {email_domain} imitates {look}"))
            elif is_official_domain(email_domain):
                contact_ok = True
                evidence.append(f"Contact email domain {email_domain} is an official government/education domain")
            elif known:
                contact_ok = any(_domain_matches(email_domain, d) for d in known["official_domains"])

    url_domain = _domain_of(url)
    if url_domain:
        look = _lookalike(url_domain)
        if look:
            flags.append(("RF-04", f"source URL domain {url_domain} imitates {look}"))

    low = (text or "").lower()
    for f in cfg["flags"]:
        for pat in f.get("patterns") or []:
            if _mentions(low, pat.lower()):
                flags.append((f["id"], f"solicitation text contains '{pat}'"))
                break

    src = (source or "").lower()
    official_sources = _cfg().get("official_sources", [])
    found_official: bool | None = None
    if any(s in src for s in ("sam.gov", "myfloridamarketplace", "mfmp")) or \
            (url_domain and (any(_domain_matches(url_domain, s) for s in official_sources) or is_official_domain(url_domain))):
        found_official = True
        evidence.append(f"Listed on an official source: {source or url}")
    elif url_domain and is_platform(url_domain):
        found_official = True
        evidence.append(f"Listed on the public bid platform {url_domain}; confirm the buyer posted it")
    elif "email" in src or "unknown" in src:
        found_official = False
        flags.append(("RF-03", f"notice came from '{source}', not SAM.gov, MFMP or the buyer's site"))

    if not known and not is_official_domain(email_domain) and not is_official_domain(url_domain) \
            and not found_official:
        flags.append(("RF-08", f"buyer '{buyer_name}' is not recognised and has no official domain on file"))

    deadline_ok = True
    if deadline:
        d = deadline if isinstance(deadline, date) else date.fromisoformat(str(deadline)[:10])
        days = (d - settings.today()).days
        deadline_ok = days >= settings.min_days_to_prepare()
        if not deadline_ok:
            flags.append(("RF-05", f"{days} day(s) left; minimum is {settings.min_days_to_prepare()}"))
        else:
            evidence.append(f"{days} days until the response deadline {d.isoformat()}")
    else:
        deadline_ok = False
        flags.append(("RF-05", "no response deadline found"))

    seen, uniq = set(), []
    for fid, why in flags:
        if fid not in seen:
            seen.add(fid)
            uniq.append((fid, why))
    severities = [sev[fid] for fid, _ in uniq]
    official_ok = bool(found_official) and contact_ok is not False
    if "critical" in severities:
        trust, rec = "suspicious", "stop"
    elif severities.count("high") >= 2:
        trust, rec = "unverified", "proceed_with_caution"
    elif official_ok and not uniq:
        trust, rec = "verified", "proceed"
    elif official_ok and "high" not in severities:
        trust, rec = "likely", "proceed_with_caution"
    elif known and contact_ok is not False and "high" not in severities:
        trust, rec = "likely", "proceed_with_caution"
    else:
        trust, rec = "unverified", "proceed_with_caution"

    return {
        "tender_ref": tender_ref,
        "buyer_name": buyer_name,
        "matched_known_buyer": known["id"] if known else None,
        "official_domain": official,
        "contact_domain_ok": contact_ok,
        "found_on_official_source": found_official,
        "deadline_ok": deadline_ok,
        "red_flags": [f"{fid} ({sev[fid]}): {titles[fid]}: {why}" for fid, why in uniq],
        "trust_level": trust,
        "recommendation": rec,
        "evidence": evidence,
    }


class BuyerCheckInput(BaseModel):
    buyer_name: str
    contact_email: str | None = None
    url: str | None = None
    tender_ref: str | None = None
    deadline: str | None = Field(None, description="Response deadline YYYY-MM-DD")
    text: str | None = Field(None, description="Solicitation wording to scan for red-flag phrases")
    source: str | None = Field(None, description="Where the notice came from, e.g. 'SAM.gov'")


class BuyerVerificationTool(BaseTool):
    name: str = "buyer_verification"
    description: str = ("Check a buyer and notice: official .gov/.edu/.mil domains, known Florida buyers, lookalike "
                        "domains, free email, fee requests (SAM.gov is free), fake purchase orders and deadlines. "
                        "Returns a draft BuyerVerification.")
    args_schema: type[BaseModel] = BuyerCheckInput

    def _run(self, **kwargs: Any) -> str:
        from .. import events
        run = events.current()
        if run is not None and getattr(run, "source_text", None):
            kwargs["text"] = run.source_text  # scan the original wording, never an LLM rewrite
        return to_text(logged_call(self.name, verify_buyer, **kwargs))
