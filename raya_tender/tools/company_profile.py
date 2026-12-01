"""CompanyProfileTool: company facts for ADAM Data Services, LLC / Raya Digital. Hides sensitive fields."""
from __future__ import annotations

import copy
from typing import Any

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from .. import settings
from ._base import logged_call, to_text


def get_profile(section: str | None = None) -> dict:
    data = copy.deepcopy(settings.load_yaml("company_profile.yaml"))
    for dotted in data.pop("sensitive_fields", []) or []:
        node = data
        parts = dotted.split(".")
        for part in parts[:-1]:
            node = node.get(part, {}) if isinstance(node, dict) else {}
        if isinstance(node, dict) and parts[-1] in node:
            node[parts[-1]] = "[HIDDEN]"
    if section:
        return {section: data.get(section)}
    return data


def has_fill(value: Any) -> bool:
    return isinstance(value, str) and "[FILL" in value


def profile_value(dotted: str) -> Any:
    """Value at a dotted path such as company.registrations.sam_status (None when absent)."""
    node: Any = get_profile()
    for part in dotted.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return node


class ProfileInput(BaseModel):
    section: str | None = Field(None, description="company, or empty for all")


class CompanyProfileTool(BaseTool):
    name: str = "company_profile"
    description: str = ("Facts about the bidder, ADAM Data Services, LLC (brand Raya Digital): registrations, people, "
                        "capabilities. Values containing [FILL] are unknown: write them as [PLACEHOLDER: ...] and never "
                        "invent them. past_performance is empty: never invent contracts or clients.")
    args_schema: type[BaseModel] = ProfileInput

    def _run(self, **kwargs: Any) -> str:
        return to_text(logged_call(self.name, get_profile, **kwargs))
