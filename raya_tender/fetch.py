"""Read-only HTTP GET for the public sources. Only the hosts below may be read."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

USER_AGENT = "Mozilla/5.0 (compatible; RayaDigital-Tender-Desk/0.1; read-only opportunity research)"
ALLOWED_HOSTS = {
    "api.sam.gov",                       # SAM.gov Get Opportunities public API (needs SAM_API_KEY)
    "vendor.myfloridamarketplace.com",   # Florida state bid details
    "api.usaspending.gov",
    "api.gsa.gov",                       # GSA CALC labor rates
}


def get(url: str, timeout: int = 40, accept: str = "application/json") -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    if host not in ALLOWED_HOSTS:
        raise PermissionError(f"{host} is not an allowed read-only source")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # GET only
        return r.read(8_000_000).decode("utf-8", errors="replace")


def get_json(url: str, timeout: int = 40) -> Any:
    return json.loads(get(url, timeout))
