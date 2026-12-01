"""Opportunity search (SAM.gov, Florida MFMP, web), scoring, partners and the model chain. No network."""
import json

import pytest

from raya_tender import discovery, florida_mfmp, sam_gov, settings, usaspending

SAM_NOTICE = {
    "noticeId": "abc123", "title": "Website Redesign and Hosting Services", "solicitationNumber": "W912-26-Q-0001",
    "fullParentPathName": "DEPT OF DEFENSE.DEPT OF THE ARMY.W6QK ACC-APG", "postedDate": "2026-11-29",
    "type": "Combined Synopsis/Solicitation", "typeOfSetAsideDescription": "Total Small Business Set-Aside (FAR 19.5)",
    "responseDeadLine": "2026-12-28T14:00:00-05:00", "naicsCode": "541511", "classificationCode": "DA01",
    "active": "Yes", "uiLink": "https://sam.gov/opp/abc123/view",
    "placeOfPerformance": {"city": {"name": "TAMPA"}, "state": {"code": "FL"}},
    "pointOfContact": [{"fullName": "Pat Lee", "email": "pat.lee@army.mil", "phone": "555"}],
    "description": "https://api.sam.gov/prod/opportunities/v1/noticedesc?noticeid=abc123",
}
FL_AD = {"agencyAdNumber": "ITN 26-01", "type": "Invitation to Negotiate", "title": "Data Analytics Dashboard Services",
         "closeDate": "2027-01-15T22:00:00.000+00:00", "status": "OPEN", "typeId": "5", "version": 2,
         "advertisementId": 777, "publishDate": "2026-11-20T15:00:00.000+00:00",
         "agency": "Department of Revenue (REV)"}


def test_sam_card_maps_fields():
    c = sam_gov.card(SAM_NOTICE)
    assert c["id"] == "sam-abc123" and c["ref"] == "W912-26-Q-0001"
    assert c["buyer"] == "Dept Of Defense / W6Qk Acc-Apg"
    assert c["closes"] == "2026-12-28" and c["location"] == "Tampa, FL" and c["sector"] == "federal"
    assert c["contact_email"] == "pat.lee@army.mil" and c["psc"] == "DA01"


def test_mfmp_card_maps_fields_and_closes_in_eastern_time():
    c = florida_mfmp.card(FL_AD)
    assert c["id"] == "fl-777" and c["closes"] == "2027-01-15" and c["published"] == "2026-11-20"
    assert c["url"].endswith("/search/bids/detail/777") and c["sector"] == "state"
    late = florida_mfmp.card(FL_AD | {"closeDate": "2027-01-16T03:00:00.000+00:00"})
    assert late["closes"] == "2027-01-15"  # 10 pm Eastern on the 15th


@pytest.mark.parametrize("item,low,high", [
    ({"title": "Website Redesign and Hosting Services", "naics": "541511", "set_aside": "Total Small Business"}, 85, 100),
    ({"title": "AI Chatbot Implementation Services", "location": "Tampa, FL"}, 70, 100),
    ({"title": "Data Analytics Dashboard Services", "state": "FL"}, 70, 100),
    ({"title": "Sources Sought: Data Engineering Support", "notice_type": "Sources Sought", "naics": "541511"}, 70, 100),
    ({"title": "Janitorial Services for Building 12"}, 0, 10),
    ({"title": "Roofing replacement", "naics": "238160"}, 0, 10),
    ({"title": "Microsoft Software License Renewal", "naics": "541519"}, 0, 50),
    ({"title": "Software development, TS/SCI clearance required", "naics": "541511"}, 0, 50),
    ({"title": "Brand name laptops and monitors"}, 0, 10),
])
def test_relevance(item, low, high):
    score = discovery.relevance(item)[0]
    assert low <= score <= high, (item["title"], score)


def test_certification_set_aside_is_noted():
    s, _, _, notes = discovery.relevance({"title": "Website development services", "set_aside": "8(a) Set-Aside"})
    assert "certification set-aside: subcontract route" in notes


def _fakes():
    sam_calls = []

    def sam(code):
        sam_calls.append(code)
        return [sam_gov.card(SAM_NOTICE)] if code == "541511" else []

    def fl():
        return [florida_mfmp.card(FL_AD), florida_mfmp.card(FL_AD | {"advertisementId": 8, "title": "Janitorial services"}),
                florida_mfmp.card(FL_AD | {"advertisementId": 9, "typeId": "1", "title": "Agency decision: website"})]

    return sam, fl, sam_calls


def test_discover_with_all_sources(isolated_outputs, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "FOUND", tmp_path)
    sam, fl, calls = _fakes()
    store = discovery.discover(7, sam_search=sam, fl_search=fl, fl_details=lambda cs: None, use_ai=False,
                               include_private=False)
    assert len(calls) == len(settings.load_yaml("tender_keywords.yaml")["naics"])
    assert set(store["items"]) == {"sam-abc123", "fl-777", "fl-8"}  # agency decision (type 1) skipped
    assert store["sources"] == ["SAM.gov", "MyFloridaMarketPlace"]
    high = discovery.list_opportunities()
    assert {i["id"] for i in high} == {"sam-abc123", "fl-777"}
    assert [i["id"] for i in discovery.list_opportunities(sector="state")] == ["fl-777"]
    # status survives a new search
    discovery.set_status("fl-777", "hidden")
    discovery.discover(7, sam_search=sam, fl_search=fl, fl_details=lambda cs: None, use_ai=False, include_private=False)
    assert discovery.load_store()["items"]["fl-777"]["status"] == "hidden"


def test_sam_limit_stops_sam_but_not_the_search(isolated_outputs, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "FOUND", tmp_path)
    _, fl, _ = _fakes()
    calls = []

    def limited(code):
        calls.append(code)
        raise RuntimeError("HTTP Error 429: Too Many Requests")

    store = discovery.discover(1, sam_search=limited, fl_search=fl, fl_details=lambda cs: None, use_ai=False,
                               include_private=False)
    assert len(calls) == 1 and "fl-777" in store["items"] and store["sources"] == ["MyFloridaMarketPlace"]


def test_without_sam_key_florida_still_works(isolated_outputs, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "FOUND", tmp_path)
    monkeypatch.delenv("SAM_API_KEY", raising=False)
    _, fl, _ = _fakes()
    store = discovery.discover(7, fl_search=fl, fl_details=lambda cs: None, use_ai=False, include_private=False)
    assert store["sam"] is False and "fl-777" in store["items"]
    events = (isolated_outputs / "runs" / store["run_id"] / "events.jsonl").read_text(encoding="utf-8")
    assert "SAM_API_KEY" in events


def test_ai_check_and_web_results(isolated_outputs, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "FOUND", tmp_path)
    sam, fl, _ = _fakes()
    web = {"web-1": {"id": "web-1", "ref": "web-1", "title": "RFP: City of Clearwater website redesign",
                     "url": "https://www.myclearwater.com/rfp", "snippet": "Proposals due Jan 10", "source": "myclearwater.com",
                     "sector": "other", "tags": []},
           "web-2": {"id": "web-2", "ref": "web-2", "title": "Top 10 web design agencies", "url": "https://blog.example",
                     "snippet": "", "source": "blog.example", "sector": "other", "tags": []}}

    def rater(items):
        return {"web-1": {"match": 92, "opportunity": True, "sector": "local", "buyer": "City of Clearwater",
                          "reason": "city website RFP"},
                "web-2": {"match": 60, "opportunity": False, "sector": "other", "buyer": None, "reason": "blog"}}

    store = discovery.discover(7, sam_search=sam, fl_search=fl, fl_details=lambda cs: None, web_searcher=lambda d: web,
                               ai_rater=rater)
    assert store["items"]["web-1"]["sector"] == "local" and store["items"]["web-1"]["score"] == 92
    assert store["items"]["web-2"]["score"] <= 20
    assert "web-1" in {i["id"] for i in discovery.list_opportunities(sector="local")}


def test_bad_window_rejected():
    with pytest.raises(ValueError):
        discovery.discover(3)


def test_to_inbox_writes_a_parseable_file(isolated_outputs, monkeypatch, tmp_path):
    from raya_tender import logic
    monkeypatch.setattr(settings, "FOUND", tmp_path)
    monkeypatch.setattr(settings, "INBOX", tmp_path / "inbox")
    (tmp_path / "inbox").mkdir()
    sam, fl, _ = _fakes()
    monkeypatch.delenv("SAM_API_KEY", raising=False)
    discovery.discover(7, sam_search=sam, fl_search=fl, fl_details=lambda cs: None, use_ai=False, include_private=False)
    path = discovery.to_inbox("sam-abc123")
    t = logic.parse_tender_text(path.read_text(encoding="utf-8"), path.name)
    assert t.buyer_type == "federal" and t.tender_ref == "W912-26-Q-0001" and t.naics_code == "541511"
    assert t.submission_deadline.isoformat() == "2026-12-28" and logic.set_aside_kind(t) == "small_business"
    assert logic.is_dod(t)


def test_usaspending_summary_ranks_primes_and_buyers(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FOUND", tmp_path)
    rows = [{"Recipient Name": "ACME IT LLC", "Award Amount": 500000, "Awarding Agency": "Department of Defense",
             "Awarding Sub Agency": "Department of the Army", "Description": "IT support", "NAICS": {"code": "541511"},
             "recipient_id": "r1"},
            {"Recipient Name": "ACME IT LLC", "Award Amount": 100000, "Awarding Agency": "Department of Defense",
             "Awarding Sub Agency": "Department of the Navy", "Description": "Data work", "NAICS": {"code": "541512"},
             "recipient_id": "r1"},
            {"Recipient Name": "Small Data Co", "Award Amount": 200000, "Awarding Agency": "Department of Veterans Affairs",
             "Awarding Sub Agency": "Veterans Health Administration", "Description": "Dashboards", "NAICS": {"code": "541511"},
             "recipient_id": "r2"}]
    sent = []

    def poster(body):
        sent.append(body)
        return {"results": rows, "page_metadata": {"hasNext": False}}

    data = usaspending.refresh("FL", poster=poster)
    assert sent[0]["filters"]["place_of_performance_locations"] == [{"country": "USA", "state": "FL"}]
    assert sent[0]["filters"]["recipient_type_names"] == ["small_business"]
    assert data["primes"][0]["name"] == "ACME IT LLC" and data["primes"][0]["awards"] == 2
    assert data["primes"][0]["url"].endswith("/recipient/r1/latest")
    assert data["buyers"][0]["name"] == "Department of the Army"
    assert usaspending.load()["awards_read"] == 3


def test_ai_rate_parses_model_answer_and_survives_bad_output():
    from raya_tender import ai_match
    items = [{"id": "a", "title": "Website"}, {"id": "b", "title": "Roofing"}]
    ok = ai_match.rate(items, ask=lambda p: 'Sure: [{"id": "a", "match": 95, "opportunity": true, "sector": "local", '
                                           '"buyer": null, "reason": "website"}, {"id": "b", "match": "x"}]', pause=0)
    assert ok == {"a": {"match": 95, "opportunity": True, "sector": "local", "buyer": None, "reason": "website"}}
    assert ai_match.rate(items, ask=lambda p: "no json here", pause=0) == {}


# ---------------- LLM provider chain ----------------
def _clear_keys(monkeypatch):
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "CEREBRAS_API_KEY", "ANTHROPIC_API_KEY",
              "OLLAMA_MODEL", "LLM_PROVIDER", "LLM_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)


def test_chain_order_and_only_configured(monkeypatch):
    _clear_keys(monkeypatch)
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    monkeypatch.setenv("GROQ_API_KEY", "groq-key")
    chain = settings.llm_candidates()
    assert [c["provider"] for c in chain] == ["groq", "openrouter"]
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    assert settings.llm_candidates()[0]["provider"] == "openrouter"


def test_stage_falls_back_to_next_provider(monkeypatch, isolated_outputs):
    from raya_tender import crew
    from raya_tender.events import RunLog
    _clear_keys(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "a")
    monkeypatch.setenv("OPENROUTER_API_KEY", "b")
    used = []

    def fake_kickoff(self, names, inputs, earlier=None):
        used.append(self.llm_cfg["provider"])
        if self.llm_cfg["provider"] == "groq":
            raise RuntimeError("Error code: 429 - rate limit exceeded")

    monkeypatch.setattr(crew.CrewRunner, "kickoff_stage", fake_kickoff)
    run = RunLog("test")
    crew._ProviderChain(run).stage(crew.STAGE_A, {})
    assert used == ["groq", "openrouter"]
    assert "provider_switch" in (run.dir / "events.jsonl").read_text(encoding="utf-8")


def test_run_finishes_with_rules_when_every_model_is_out(monkeypatch, isolated_outputs):
    """Free quotas can run out mid-run: the crew still produces a package, marked as done by rules."""
    from raya_tender import crew
    _clear_keys(monkeypatch)
    monkeypatch.setenv("GROQ_API_KEY", "a")
    monkeypatch.setattr(crew, "market_rates", lambda cat: None)  # no network in tests

    def limited(self, names, inputs, earlier=None):
        raise RuntimeError("Error code: 429 - rate limit exceeded")

    monkeypatch.setattr(crew.CrewRunner, "kickoff_stage", limited)
    res = crew.run_live(file="SAMPLE_county_website.md")
    assert res["status"] == "pending"
    folder = isolated_outputs / "pending" / res["package_id"]
    memo = json.loads((folder / "data" / "memo.json").read_text(encoding="utf-8"))
    assert any("built-in rules" in r for r in memo["reasons"])
    assert memo["recommendation"] != "GO"  # estimated rates -> at best GO_WITH_CONDITIONS
