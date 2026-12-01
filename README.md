# Raya Digital Tender Crew

Finds US government and private requests for IT services, scores them for **Raya Digital** (a brand of
**ADAM Data Services, LLC**, Tampa, Florida), and runs a seven-agent CrewAI crew that checks the buyer,
matches the requirements to the company's services, works out the bidding role, prices the labor and drafts
the response.

> **The system never submits, emails, uploads, pays or signs anything.** Its last action is to write a
> package to `outputs/pending/`. A person approves it, and a person submits it by hand.

Built for a new small business with **no past performance**: it looks for small business set-asides,
Sources Sought / RFI notices and local Florida work, tells you when to go in as a subcontractor instead of
a prime, lists the primes to approach, and never invents contracts or clients.

## Run it

```powershell
cd raya-digital
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
copy .env.example .env          # then add keys (see below)

.venv\Scripts\python -m raya_tender web     # dashboard on http://127.0.0.1:8765
```

## How you use it

1. **Opportunities tab.** Choose *Last day*, *7 days* or *30 days* and **Find opportunities**. Every result
   gets a match % for the company's services; the list shows those at **70 % or more**. Filter by
   Federal, State, Local, Education or Private.
2. On a promising one, choose **Run the crew**. The notice (with the full SAM.gov description when there is
   a key) is saved to `tenders/inbox/` and the seven agents start. This step uses the language model.
3. **Agents tab.** Watch each agent start, call its tools, stamp the file and hand it on.
4. **Packages tab.** Read the bid / no-bid memo and the drafts, see what blocks approval, approve or reject.
5. **Partners tab.** Small businesses that won federal IT contracts in Florida in the last 12 months
   (teaming targets) and the agencies that bought the work, plus the company's registration checklist.
6. **Services tab.** The service catalog, fixed-price packages and the labor rate card, with a box to test
   how a requirement matches.

You can also drop your own solicitation files (pdf, docx, md, txt) into `tenders/inbox/`.

## Where opportunities come from

| Source | What | Key |
|---|---|---|
| SAM.gov Get Opportunities API | Federal notices for the NAICS codes in `knowledge/tender_keywords.yaml` (541511, 541512, 541519, 518210, 541611, 541690). One request per code, cached 6 hours. Award notices and justifications are skipped. | `SAM_API_KEY` (free) |
| MyFloridaMarketPlace Vendor Bid System | Every open State of Florida bid (ITB, ITN, RFP, RFI), with the detail page of the relevant ones. | none |
| Web search (Serper) | City, county, school district, nonprofit and private RFPs (queries in `tender_keywords.yaml`). An optional AI check decides which results are real requests. | `SERPER_API_KEY` (free tier) |
| USAspending.gov | Partners tab: past federal IT awards in a state. | none |
| GSA CALC | Market check: our hourly rates against small-business GSA ceiling rates. | none |

All POST requests go through `raya_tender/readonly_api.py` (only the MFMP search, USAspending search and
Serper are allowed) and all GET requests through `raya_tender/fetch.py` (a fixed list of hosts); the
no-submit test enforces both. Linked by hand on the Opportunities tab: SBA SubNet, DemandStar, City of
Tampa, Hillsborough County, Hillsborough schools, USF and APEX Accelerators (free counselling).

## The seven agents

| # | Agent | Produces | Tools |
|---|---|---|---|
| 1 | Opportunity Scout | `Tender` record (notice type, set-aside, NAICS, deadlines, scope) | sources, file reader, web |
| 2 | Buyer & Solicitation Verifier | `BuyerVerification`; **stops scams here** (paid "SAM registration", look-alike .gov domains, fake POs) | buyer check |
| 3 | Capability Matcher | `FitReport`: each requirement to a service; core team, bench or teaming partner | service search |
| 4 | Compliance & Eligibility Officer | `ComplianceReport`: role (PRIME, PRIME_WITH_SUB, SUBCONTRACTOR, NOT_ELIGIBLE), US-01..US-27 rules, past performance strategy | compliance checklist, profile |
| 5 | Pricing Analyst | `PriceQuote` from burdened labor rates or Raya Digital packages, with a GSA market check | pricing calculator |
| 6 | Proposal Writer | cover letter, technical and management proposal, price proposal, compliance matrix, capability statement | templates, profile |
| 7 | Bid Manager | `GoNoGoMemo` with a 0-100 score | templates |

Hard rules enforced in code: the verifier can only tighten the deterministic buyer check; packages use the
pricing tool's numbers only; suspicious buyer or a non-competitive notice -> NO_GO; missing or estimated
labor rates -> at best GO_WITH_CONDITIONS; unknown facts become `[PLACEHOLDER: ...]` and block approval;
"no past performance" is stated honestly (FAR 15.305(a)(2)(iv) neutral rating for federal bids).

If every free model is out of quota, a step is finished by the built-in rules, so a run always ends with a
package. Language model setup (Groq, Gemini, OpenRouter, Cerebras, Anthropic, Ollama fallback chain) is
in `.env.example`; check it with `python -m raya_tender check-llm`.

## CLI

```powershell
python -m raya_tender find --days 7 [--all] [--ai]   # search and score opportunities
python -m raya_tender partners --state FL            # teaming partners and buying agencies
python -m raya_tender run --opportunity <id>         # crew on one opportunity (sam-..., fl-..., web-...)
python -m raya_tender run --file <name>              # crew on a file in tenders/inbox/
python -m raya_tender check-llm
python -m raya_tender list
python -m raya_tender approve <package_id> --by "Name" --note "..." [--override "reason"]
python -m raya_tender reject  <package_id> --by "Name" --reason "..."
python -m pytest                                     # tests (fixtures, no network, no key)
```

## Before real bids

Everything the company must still do or confirm is marked **[FILL]** or **[VERIFY]** in
`knowledge/company_profile.yaml` and shown on the Partners tab. The most important:

1. **Register ADAM Data Services, LLC on SAM.gov** (free; get the UEI and CAGE; complete reps and certs and
   the small business size representation). Then request the SAM API key with an entity role.
2. **Confirm the labor rates** in `knowledge/labor_rates.csv` (they are estimates; set `verified=yes`), and
   the overhead, G&A and fee in `knowledge/pricing_rules.yaml`, ideally with an accountant.
3. Florida: MyFloridaMarketPlace vendor registration, Florida Substitute W-9, E-Verify, the 2026 Sunbiz
   annual report, a current local business tax receipt, and the status of the Tampa SLBE application.
4. Register "Raya Digital" as a fictitious name (DBA) on Sunbiz, or bid in the LLC's name only.
5. Use a company-domain email for bids, get general and professional liability insurance, and check the
   Tampa 33610 address on the SBA HUBZone map.
6. Get signed letters of commitment from bench experts before naming them in a bid.
