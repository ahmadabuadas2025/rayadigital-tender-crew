"""No-LLM test pipeline. Test helper only: not exposed in the app.

Runs all 7 agent steps with rules and tools only, using fake sample rates, and writes a
full package marked SAMPLE. Emits the same events as a live run, so the
dashboard shows the agents handing work to each other.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from raya_tender import logic, settings
from raya_tender.events import AGENTS, RunLog
from raya_tender.narrate import describe
from raya_tender.package import mark_seen, write_package, write_rejected
from raya_tender.schemas import BuyerVerification, PriceQuote
from raya_tender.tools._base import logged_call
from raya_tender.tools.buyer_check import verify_buyer
from raya_tender.tools.service_search import search_services
from raya_tender.tools.company_profile import get_profile
from raya_tender.tools.compliance import checklist
from raya_tender.tools.pricing import calculate_quote

FIXTURES = __import__("pathlib").Path(__file__).parent / "fixtures"
SAMPLE_RATES = FIXTURES / "labor_rates.SAMPLE.csv"
from raya_tender.tools.sources import get_sources
from raya_tender.tools.templates import get_template
from raya_tender.tools.tender_reader import read_tender_file

AGENT_NAMES = dict(AGENTS)
SAMPLE_FILE = "SAMPLE_county_website.md"


class Step:
    """Context manager for one agent's turn: start event, work, finish event with a stamp."""

    def __init__(self, run: RunLog, key: str, task: str, pace: float):
        self.run, self.key, self.task, self.pace = run, key, task, pace

    def __enter__(self) -> "Step":
        self.run.active_agent = self.key
        self.run.emit("agent_started", f"{AGENT_NAMES[self.key]} started: {self.task}", agent=self.key, task=self.task)
        self._sleep(0.6)
        return self

    def _sleep(self, k: float = 1.0) -> None:
        if self.pace:
            time.sleep(self.pace * k)

    def finish(self, output: Any) -> None:
        stamp, summary, tone = describe(self.key, output)
        idx = [k for k, _ in AGENTS].index(self.key) + 1
        self.run.write_json(f"{idx:02d}_{self.key}.json", output)
        self._sleep(0.6)
        self.run.emit("agent_finished", summary, agent=self.key, stamp=stamp, tone=tone, output=output)

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc:
            self.run.emit("error", f"{AGENT_NAMES[self.key]} failed: {exc}", agent=self.key)
        self.run.active_agent = None


def run_dry(file: str = SAMPLE_FILE, pace: float = 0.0, run: RunLog | None = None,
            rates: Path | None = SAMPLE_RATES) -> dict:
    settings.ensure_dirs()
    run = run or RunLog("dry", label=file)
    sample = Path(file).name.upper().startswith("SAMPLE")
    with run:
        run.emit("run_started", f"Dry run on {file} (no LLM, sample rates)", file=file, mode="dry")
        result = _pipeline(run, file, pace, rates, sample)
        run.emit("run_finished", result["message"], **{k: v for k, v in result.items() if k != "message"})
    return result | {"run_id": run.run_id}


def _pipeline(run: RunLog, file: str, pace: float, rates: Path | None, sample: bool) -> dict:
    def handoff(src: str, dst: str, what: str) -> None:
        run.emit("handoff", f"{AGENT_NAMES[src]} → {AGENT_NAMES[dst]}: {what}", agent=src, to=dst, what=what)

    # 1. Scout ---------------------------------------------------------------
    with Step(run, "scout", "Read the notice and capture every detail", pace) as s:
        logged_call("tender_sources", get_sources)
        text = logged_call("tender_file_reader", read_tender_file, path=file)
        run.write_text("input_tender.txt", text)
        tender = logic.parse_tender_text(text, Path(file).name)
        s.finish(tender)
    handoff("scout", "verifier", "tender record")

    # 2. Verifier --------------------------------------------------------------
    with Step(run, "verifier", "Check the buyer is real and the notice is genuine", pace) as s:
        raw = logged_call("buyer_verification", verify_buyer, buyer_name=tender.buyer_name,
                          contact_email=tender.contact_email, url=tender.source_url, tender_ref=tender.tender_ref,
                          deadline=tender.submission_deadline.isoformat() if tender.submission_deadline else None,
                          text=tender.raw_text_excerpt, source=tender.source)
        ver = BuyerVerification(**raw)
        s.finish(ver)

    pkg_id = logic.package_id(tender)
    if ver.recommendation == "stop":
        folder = write_rejected(pkg_id, tender, ver, run.run_id, sample)
        mark_seen(tender)
        run.emit("tender_stopped", f"Stopped: {len(ver.red_flags)} red flag(s). Written to outputs/rejected/",
                 agent="verifier", package_id=pkg_id, red_flags=ver.red_flags)
        return {"status": "stopped", "package_id": pkg_id, "path": str(folder),
                "message": f"Tender stopped by the verifier. See outputs/rejected/{pkg_id}"}
    handoff("verifier", "matcher", f"buyer {ver.trust_level}")

    # 3. Matcher -------------------------------------------------------------
    with Step(run, "matcher", "Map each requirement to a company service", pace) as s:
        for item in tender.requested_items:
            logged_call("service_search", search_services, query=item, top_k=3)
            s._sleep(0.25)
        fit = logic.fit_report(tender)
        s.finish(fit)
    handoff("matcher", "compliance", "fit report")

    # 4. Compliance ------------------------------------------------------------
    with Step(run, "compliance", "Decide the bidder route and list every requirement", pace) as s:
        logged_call("company_profile", get_profile, section="company")
        route, _ = logic.choose_route(tender, fit)
        logged_call("compliance_checklist", checklist, sector=tender.buyer_type, bidder_route=route,
                    florida=logic.is_florida(tender), text=logic.blob(tender))
        comp = logic.compliance_report(tender, fit)
        s.finish(comp)
    handoff("compliance", "pricing", f"route {comp.bidder_route}")

    # 5. Pricing -------------------------------------------------------------
    with Step(run, "pricing", "Price every matched line with the calculator", pace) as s:
        res = logged_call("pricing_calculator", calculate_quote, rates_path=rates,
                          **logic.pricing_inputs(tender, fit, comp))
        quote: PriceQuote = res["quote"]
        if sample:
            quote.assumptions.insert(0, "SAMPLE RATES: from labor_rates.SAMPLE.csv; not real.")
        run.write_json("05_pricing_breakdown.json", {"breakdown": res["breakdown"], "flags": res["flags"]})
        s.finish(quote)
    handoff("pricing", "writer", "price quote")

    # 6. Writer --------------------------------------------------------------
    with Step(run, "writer", "Draft the proposal from templates and verified facts", pace) as s:
        for t in ["cover_letter", "technical_proposal", "financial_proposal", "compliance_matrix", "capability_statement"]:
            logged_call("proposal_template", get_template, template_name=t)
            s._sleep(0.2)
        logged_call("company_profile", get_profile)
        prop = logic.proposal_draft(tender, fit, comp, quote, sample=sample)
        s.finish(prop)
    handoff("writer", "manager", "proposal draft")

    # 7. Manager -------------------------------------------------------------
    with Step(run, "manager", "Review the package and recommend bid or no-bid", pace) as s:
        memo = logic.review_memo(tender, ver, fit, comp, quote, prop)
        s.finish(memo)

    folder = write_package(pkg_id, tender, ver, fit, comp, quote, prop, memo, logic.memo_md(tender, memo, sample),
                           run.run_id, sample)
    mark_seen(tender)
    run.emit("package_written", f"Package written to outputs/pending/{pkg_id}. Waiting for a person to approve.",
             package_id=pkg_id, recommendation=memo.recommendation, score=memo.score)
    return {"status": "pending", "package_id": pkg_id, "path": str(folder), "recommendation": memo.recommendation,
            "score": memo.score, "message": f"{memo.recommendation} ({memo.score}/100). Package in outputs/pending/{pkg_id}"}

