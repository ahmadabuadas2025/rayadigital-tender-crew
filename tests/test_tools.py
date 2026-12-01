"""Buyer verification, service search, compliance routes."""
from pathlib import Path

from raya_tender import logic
from raya_tender.crew import _stricter
from raya_tender.schemas import BuyerVerification, FitReport, Tender
from raya_tender.tools.buyer_check import verify_buyer
from raya_tender.tools.service_search import search_services

FIX = Path(__file__).parent / "fixtures"


def _tender(name: str) -> Tender:
    return logic.parse_tender_text((FIX / name).read_text(encoding="utf-8"), name)


def test_scam_sample_is_suspicious_and_stops():
    t = _tender("SAMPLE_scam.md")
    v = verify_buyer(t.buyer_name, t.contact_email, t.source_url, t.tender_ref, t.submission_deadline, t.raw_text_excerpt,
                     t.source)
    assert v["trust_level"] == "suspicious" and v["recommendation"] == "stop"
    joined = " ".join(v["red_flags"])
    assert "RF-02" in joined and "RF-04" in joined  # SAM fee + look-alike sam-gov domain


def test_county_sample_is_verified():
    t = _tender("SAMPLE_county_website.md")
    v = verify_buyer(t.buyer_name, t.contact_email, t.source_url, t.tender_ref, t.submission_deadline, t.raw_text_excerpt,
                     t.source)
    assert v["matched_known_buyer"] == "hillsborough"
    assert v["trust_level"] == "verified" and v["recommendation"] == "proceed"


def test_lookalike_gov_domain_is_critical():
    v = verify_buyer("City of Tampa", "bids@tampa-gov.net", None, "X1", "2026-12-30", "", "email")
    assert v["recommendation"] == "stop" and any("RF-04" in f for f in v["red_flags"])
    ok = verify_buyer("City of Tampa", "purchasing@tampagov.net", None, "X1", "2026-12-30", "", "tampa.gov")
    assert not any("RF-04" in f for f in ok["red_flags"])


def test_private_domain_with_city_name_is_not_a_lookalike():
    v = verify_buyer("Visit Tampa Bay", "rfp@visittampabay.com", "https://www.visittampabay.com/rfp", None,
                     "2026-12-30", "", "web search")
    assert not any("RF-04" in f for f in v["red_flags"])


def test_short_deadline_flagged():
    v = verify_buyer("Department of Veterans Affairs", "a@va.gov", None, "X", "2026-12-02", "", "SAM.gov")
    assert not v["deadline_ok"] and any("RF-05" in f for f in v["red_flags"])


def test_negated_fee_is_not_a_red_flag():
    v = verify_buyer("City of Tampa", "a@tampagov.net", None, "X", "2026-12-30",
                     "There is no registration fee and no bid fee for this solicitation.", "tampa.gov")
    assert not any("RF-02" in f for f in v["red_flags"])


def test_llm_only_stop_is_downgraded_but_stays_suspicious():
    det = verify_buyer("City of Tampa", "a@tampagov.net", None, "X", "2026-12-30", "", "tampa.gov")
    llm = BuyerVerification(buyer_name="City of Tampa", deadline_ok=True, trust_level="suspicious",
                            recommendation="stop", red_flags=["model thinks it is odd"])
    v = _stricter(llm, det)
    assert v.recommendation == "proceed_with_caution" and v.trust_level == "suspicious"


def test_service_search_maps_common_requirements():
    cases = {"Redesign the city website to WCAG 2.1 AA": "RD-WEB",
             "AI chatbot for resident questions": "RD-AIVOICE",
             "Power BI dashboards": "AD-BI",
             "ETL pipelines into Snowflake": "AD-DE",
             "Salesforce Service Cloud implementation": "AD-SF",
             "Migrate applications to AWS with Terraform": "AD-CLOUD",
             "mass notification text messaging": "RD-MKT"}
    for q, want in cases.items():
        assert search_services(q, top_k=1)[0]["id"] == want, q


def test_out_of_scope_work_needs_a_partner():
    t = Tender(title="x", buyer_name="City of Tampa", buyer_type="local", source="tampa.gov",
               requested_items=["Install network cabling and switches", "Janitorial services"])
    fit = logic.fit_report(t)
    assert fit.lines[0].delivery == "teaming_partner" and fit.lines[0].match_level == "none"
    assert fit.lines[1].delivery == "none"


def test_routes():
    def route(**kw) -> str:
        t = Tender(title=kw.pop("title", "Website redesign"), buyer_name="Agency", buyer_type="federal",
                   source="SAM.gov", **kw)
        return logic.choose_route(t, FitReport(lines=[], coverage_percent=0, overall_fit="weak"))[0]
    assert route(set_aside="Total Small Business Set-Aside (FAR 19.5)") == "PRIME"
    assert route(set_aside="8(a) Set-Aside (FAR 19.8)") == "SUBCONTRACTOR"
    assert route(set_aside="Service-Disabled Veteran-Owned Small Business (SDVOSB) Set-Aside") == "SUBCONTRACTOR"
    assert route(notice_type="Award Notice") == "NOT_ELIGIBLE"
    assert route(notice_type="Sources Sought", set_aside="8(a) Set-Aside") == "SUBCONTRACTOR"
    assert route(notice_type="Sources Sought") == "PRIME"
    assert route(estimated_value_usd=25_000_000) == "SUBCONTRACTOR"
    assert route(title="Software support, Top Secret clearance required") == "SUBCONTRACTOR"


def test_compliance_rules_follow_the_sector():
    county = _tender("SAMPLE_county_website.md")
    c = logic.compliance_report(county, logic.fit_report(county))
    applies = {r.rule_id for r in c.requirements if r.applies}
    assert {"US-16", "US-17", "US-13", "US-08"} <= applies and "US-01" not in applies
    us08 = next(r for r in c.requirements if r.rule_id == "US-08")
    assert us08.status == "not_met" and any(b.startswith("US-08") for b in c.blocking_issues)
    fed = _tender("SAMPLE_federal_sources_sought.md")
    c2 = logic.compliance_report(fed, logic.fit_report(fed))
    applies2 = {r.rule_id for r in c2.requirements if r.applies}
    assert {"US-01", "US-03", "US-27", "US-07"} <= applies2 and "US-16" not in applies2
    assert c2.bidder_route == "PRIME" and "neutral" in c2.past_performance_strategy


def test_parse_reads_us_fields():
    t = _tender("SAMPLE_federal_sources_sought.md")
    assert t.buyer_type == "federal" and t.naics_code == "541511"
    assert logic.set_aside_kind(t) == "small_business" and logic.is_early_stage(t) and logic.is_florida(t)
    assert len(t.requested_items) == 3
