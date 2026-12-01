"""ComplianceChecklistTool: returns the US federal, Florida and local rules that apply to a tender."""
from __future__ import annotations

from typing import Any

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from .. import settings
from ._base import logged_call, to_text


def _applies(cond: dict, sector: str, route: str, florida: bool, set_aside_program: bool,
             small_business_set_aside: bool, dod: bool, text: str) -> bool:
    if not cond:
        return False
    if "sectors" in cond and sector not in cond["sectors"]:
        return False
    if "routes" in cond and route not in cond["routes"]:
        return False
    if cond.get("florida") and not florida:
        return False
    if cond.get("set_aside_program") and not set_aside_program:
        return False
    if cond.get("small_business_set_aside") and not small_business_set_aside:
        return False
    if cond.get("dod") and not dod:
        return False
    if "text_any" in cond and not any(w.lower() in text for w in cond["text_any"]):
        return False
    return True


def rules() -> list[dict]:
    return settings.load_yaml("us_compliance_rules.yaml")["rules"]


def checklist(sector: str, bidder_route: str, florida: bool = False, set_aside_program: bool = False,
              small_business_set_aside: bool = False, dod: bool = False, text: str = "") -> list[dict]:
    low = f" {(text or '').lower()} "
    out = []
    for r in rules():
        applies = _applies(r.get("applies_when") or {}, sector, bidder_route, florida, set_aside_program,
                           small_business_set_aside, dod, low)
        out.append({"rule_id": r["id"], "title": r["title"], "description": r["description"], "applies": applies,
                    "owner": r["owner"], "blocking": bool(r["blocking"]), "evidence_needed": r.get("evidence_needed"),
                    "verify": bool(r.get("verify")), "source": r.get("source"),
                    "profile_key": r.get("profile_key"), "met_values": r.get("met_values")})
    return out


class ComplianceInput(BaseModel):
    sector: str = Field(..., description="federal | state | local | education | private | other")
    bidder_route: str = Field(..., description="PRIME | PRIME_WITH_SUB | SUBCONTRACTOR")
    florida: bool = Field(False, description="Buyer or place of performance in Florida")
    set_aside_program: bool = Field(False, description="Set-aside needs 8(a)/WOSB/HUBZone/SDVOSB certification")
    small_business_set_aside: bool = Field(False, description="Total or partial small business set-aside")
    dod: bool = Field(False, description="Department of Defense buyer")
    text: str = Field("", description="Tender title and text, to match keyword rules (clearance, bonds, HIPAA...)")


class ComplianceChecklistTool(BaseTool):
    name: str = "compliance_checklist"
    description: str = ("List the US federal, Florida and local procurement rules (US-01..US-27) with whether each "
                        "applies for a given sector, route, set-aside, DoD status and tender wording.")
    args_schema: type[BaseModel] = ComplianceInput

    def _run(self, **kwargs: Any) -> str:
        return to_text(logged_call(self.name, checklist, **kwargs))
