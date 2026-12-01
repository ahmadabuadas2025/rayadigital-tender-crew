"""PricingCalculatorTool: the ONLY source of numbers in a bid.

Deterministic Python. Agents may not invent or change numbers.
Labor lines: direct rate (knowledge/labor_rates.csv) x (1+fringe) x (1+overhead) x (1+G&A) x (1+fee).
Package lines: Raya Digital's list prices (knowledge/service_catalog.json packages).
A labor category without a rate -> line status NEEDS_RATE and the quote is incomplete.
Rates still marked verified=no are priced, but the quote says so and approval is blocked until a
person confirms them.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Callable, Literal

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from .. import settings
from ..schemas import PriceLine, PriceQuote
from ._base import logged_call, to_text
from .service_search import get_package, get_service

RATES = settings.KNOWLEDGE / "labor_rates.csv"


def _r(x: float) -> float:
    return round(x + 0.0, 2)


def load_rates(path: Path | None = None) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    with open(path or RATES, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            rate = (row.get("direct_rate_usd") or "").strip()
            row["direct_rate_usd"] = float(rate) if rate else None
            row["verified"] = (row.get("verified") or "").strip().lower() in ("yes", "y", "true", "1")
            rows[row["labor_category"].strip().lower()] = row
    return rows


def calculate_quote(
    lines: list[dict],
    trips: int = 0,
    local_trips: int = 0,
    hosting_months: int = 0,
    sector: str = "federal",
    route: str = "PRIME",
    fee_override: float | None = None,
    tender_ref: str | None = None,
    rates_path: Path | None = None,
    rules: dict | None = None,
    market: Callable[[str], dict | None] | None = None,
) -> dict[str, Any]:
    """lines = [{service_id, labor_category, hours, description?}] or [{service_id, package_id, months}]."""
    rules = rules or settings.pricing_rules()
    rates = load_rates(rates_path)
    lab, odc, fees, mc = rules["labor"], rules["odc"], rules.get("fees", {}), rules.get("market_check", {})
    pct = lambda v: float(v or 0) / 100.0  # noqa: E731
    fee_pct = float(fee_override) if fee_override is not None else float(lab["fee_percent"])
    burden = (1 + pct(lab["fringe_percent"])) * (1 + pct(lab["overhead_percent"])) * (1 + pct(lab["ga_percent"]))
    mfmp = pct(fees.get("mfmp_transaction_fee_percent")) if (sector in (fees.get("apply_mfmp_fee_when") or [])
                                                             and route != "SUBCONTRACTOR") else 0.0

    out: list[PriceLine] = []
    breakdown: list[dict] = []
    missing: list[str] = []
    unverified: set[str] = set()
    market_notes: list[str] = []
    cost = 0.0
    hours_total = 0.0
    for item in lines:
        sid = item.get("service_id") or "GENERAL"
        svc = get_service(sid) or {}
        if item.get("package_id"):
            pkg = get_package(item["package_id"])
            if not pkg:
                raise ValueError(f"unknown package {item['package_id']}")
            months = float(item.get("months") or item.get("quantity") or 12)
            unit = _r(pkg["monthly_usd"] * (1 + mfmp))
            total = _r(unit * months)
            out.append(PriceLine(service_id=sid, description=f"{pkg['name']} ({pkg['includes']})", unit="month",
                                 quantity=months, unit_price_usd=unit, line_total_usd=total, status="priced"))
            cost += total / (1 + fee_pct / 100)
            breakdown.append({"package_id": pkg["id"], "months": months, "unit_price": unit, "line_total": total})
            setup = float(item.get("setup_usd", pkg.get("setup_usd") or 0))
            if setup:
                s_unit = _r(setup * (1 + mfmp))
                out.append(PriceLine(service_id=sid, description=f"{pkg['name']}: one-time build fee", unit="each",
                                     quantity=1, unit_price_usd=s_unit, line_total_usd=s_unit, status="priced"))
                cost += s_unit / (1 + fee_pct / 100)
            continue
        cat = str(item.get("labor_category") or "").strip()
        hours = float(item.get("hours") or item.get("quantity") or 0)
        if hours <= 0:
            raise ValueError(f"hours must be positive for {sid} / {cat}")
        desc = item.get("description") or f"{svc.get('name', sid)}: {cat}"
        row = rates.get(cat.lower())
        if not row or row["direct_rate_usd"] is None:
            missing.append(f"{cat}: no direct rate in labor_rates.csv")
            out.append(PriceLine(service_id=sid, description=desc, labor_category=cat, unit="hour", quantity=hours,
                                 status="NEEDS_RATE"))
            breakdown.append({"service_id": sid, "labor_category": cat, "status": "NEEDS_RATE"})
            continue
        direct = row["direct_rate_usd"]
        if not row["verified"]:
            unverified.add(cat)
        loaded = direct * burden
        unit = _r(loaded * (1 + fee_pct / 100) * (1 + mfmp))
        total = _r(unit * hours)
        cost += loaded * hours + total * mfmp / (1 + mfmp)
        hours_total += hours
        out.append(PriceLine(service_id=sid, description=desc, labor_category=cat, unit="hour", quantity=hours,
                             direct_rate_usd=_r(direct), unit_price_usd=unit, line_total_usd=total, status="priced"))
        breakdown.append({"service_id": sid, "labor_category": cat, "hours": hours, "direct": _r(direct),
                          "loaded_cost_rate": _r(loaded), "price_rate": unit, "line_total": total})

    if not out:
        missing.append("No matched service to price")
    odc_cost = trips * float(odc["travel_per_trip_usd"]) + local_trips * float(odc["local_trip_usd"]) + \
        hosting_months * float(odc["hosting_per_month_usd"])
    odc_price = _r(odc_cost * (1 + pct(lab["ga_percent"])))
    cost += odc_cost

    # Market check: our hourly price vs small-business GSA ceiling rates for the same labor category.
    if market and mc.get("enabled", True):
        for cat in sorted({l.labor_category for l in out if l.labor_category and l.unit_price_usd}):
            stats = market(cat)
            mine = next(l.unit_price_usd for l in out if l.labor_category == cat and l.unit_price_usd)
            if not stats:
                continue
            where = ("above the 75th percentile" if mine > stats["p75"] else
                     "below the 25th percentile" if mine < stats["p25"] else "within the middle range")
            market_notes.append(f"{cat}: our rate {mine:,.2f}/h is {where} of {stats['n']} GSA small-business ceiling "
                                f"rates (25th {stats['p25']:,.2f}, median {stats['median']:,.2f}, 75th {stats['p75']:,.2f})")

    complete = not missing
    assumptions = [
        f"Burden: fringe {lab['fringe_percent']}%, overhead {lab['overhead_percent']}%, G&A {lab['ga_percent']}% "
        f"(loaded cost = direct x {burden:.4f}); fee {fee_pct}%{' (override)' if fee_override is not None else ''}",
        f"Other direct costs at cost plus G&A: {trips} trip(s) x {odc['travel_per_trip_usd']}, {local_trips} local "
        f"visit(s) x {odc['local_trip_usd']}, {hosting_months} hosting month(s) x {odc['hosting_per_month_usd']}",
    ]
    if mfmp:
        assumptions.append(f"MyFloridaMarketPlace transaction fee {fees['mfmp_transaction_fee_percent']}% built into "
                           f"every rate [VERIFY current rate]")
    if any(l.unit != "hour" for l in out):
        assumptions.append("Package lines use Raya Digital list prices; cost assumed at list / (1 + fee)")
    if unverified:
        assumptions.append("Estimated direct rates not yet confirmed: " + ", ".join(sorted(unverified)))
    q = PriceQuote(tender_ref=tender_ref, lines=out, odc_usd=odc_price, assumptions=assumptions,
                   missing_costs=missing, complete=complete, rates_verified=not unverified,
                   market_check=market_notes, total_hours=_r(hours_total))
    flags: list[str] = []
    if complete:
        labor_total = _r(sum(l.line_total_usd for l in out))
        total = _r(labor_total + odc_price)
        q.labor_total_usd, q.total_usd, q.total_cost_usd = labor_total, total, _r(cost)
        q.gross_margin_usd = _r(total - cost)
        q.gross_margin_percent = _r((total - cost) / total * 100) if total else 0.0
        if q.gross_margin_percent < float(lab["min_fee_percent"]) * 0.9:
            flags.append(f"Margin {q.gross_margin_percent}% is under the {lab['min_fee_percent']}% minimum fee")
    else:
        priced = [l.line_total_usd for l in out if l.line_total_usd is not None]
        flags.append(f"Incomplete: {len(missing)} line(s) need a rate. Priced lines so far total {_r(sum(priced))} USD.")
    if unverified:
        flags.append(f"{len(unverified)} labor rate(s) are estimates (verified=no in labor_rates.csv)")
    flags += [n for n in market_notes if "above the 75th" in n]
    return {"quote": q, "breakdown": breakdown, "flags": flags}


class PricingLineIn(BaseModel):
    service_id: str = Field(..., description="Service id from the fit report, e.g. AD-DE")
    labor_category: str | None = Field(None, description="Labor category from labor_rates.csv (labor lines)")
    hours: float | None = Field(None, description="Hours for this labor category")
    package_id: str | None = Field(None, description="Fixed-price package id, e.g. RD-PKG-WEB (instead of labor)")
    months: float | None = Field(None, description="Months for a package line")
    description: str = Field("", description="Short description of the line")


class PricingInput(BaseModel):
    lines: list[PricingLineIn] = Field(..., description="Labor lines (service_id, labor_category, hours) or package lines")
    trips: int = Field(0, description="Out-of-state trips")
    local_trips: int = Field(0, description="Local Tampa Bay visits")
    hosting_months: int = Field(0, description="Months of hosting/tooling to pass through")
    sector: Literal["federal", "state", "local", "education", "private", "other"] = "federal"
    route: Literal["PRIME", "PRIME_WITH_SUB", "SUBCONTRACTOR", "NOT_ELIGIBLE"] = "PRIME"
    fee_override: float | None = Field(None, description="Optional fee % set by a human")
    tender_ref: str | None = None


class PricingCalculatorTool(BaseTool):
    name: str = "pricing_calculator"
    description: str = ("Deterministic bid pricing. The ONLY allowed source of prices. Give it labor lines "
                        "(service_id, labor_category, hours) or package lines; it returns the PriceQuote, the "
                        "per-line breakdown and a market check against GSA rates.")
    args_schema: type[BaseModel] = PricingInput
    rates_path: Path | None = None
    use_market: bool = True

    def _run(self, **kwargs: Any) -> str:
        kwargs["lines"] = [l.model_dump() if isinstance(l, BaseModel) else dict(l) for l in kwargs.get("lines") or []]
        market = None
        if self.use_market:
            from ..calc import market_rates
            market = market_rates
        result = logged_call(self.name, calculate_quote, rates_path=self.rates_path, market=market, **kwargs)
        from .. import events
        run = events.current()
        if run is not None:
            run.last_quote = result  # the crew packages these exact numbers, not the LLM's copy
        return to_text({"quote": result["quote"].model_dump(), "breakdown": result["breakdown"], "flags": result["flags"]})
