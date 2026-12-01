"""Pricing calculator: the only source of numbers."""
from pathlib import Path

import pytest

from raya_tender.calc import market_rates, percentiles
from raya_tender.tools.pricing import RATES, calculate_quote, load_rates

SAMPLE = Path(__file__).parent / "fixtures" / "labor_rates.SAMPLE.csv"
RULES = {
    "labor": {"fringe_percent": 0, "overhead_percent": 10, "ga_percent": 8, "fee_percent": 12, "min_fee_percent": 6},
    "odc": {"travel_per_trip_usd": 1000, "local_trip_usd": 50, "hosting_per_month_usd": 40},
    "fees": {"mfmp_transaction_fee_percent": 1.0, "apply_mfmp_fee_when": ["state"]},
    "market_check": {"enabled": True},
}


def test_formula_on_known_inputs():
    res = calculate_quote([{"service_id": "AD-DE", "labor_category": "Data Engineer", "hours": 100}],
                          trips=1, rates_path=SAMPLE, rules=RULES)
    q = res["quote"]
    # 60 x 1.10 x 1.08 = 71.28 loaded; x 1.12 = 79.8336 -> 79.83
    assert q.lines[0].unit_price_usd == 79.83
    assert q.lines[0].line_total_usd == 7983.00
    assert q.odc_usd == 1080.00  # 1 trip x 1000 + 8% G&A
    assert q.total_usd == 9063.00
    assert q.total_cost_usd == 8128.00  # 7128 labor + 1000 travel
    assert q.gross_margin_usd == 935.00
    assert q.complete and q.rates_verified


def test_state_buyer_gets_mfmp_fee_built_in():
    base = calculate_quote([{"service_id": "AD-DE", "labor_category": "Data Engineer", "hours": 10}],
                           rates_path=SAMPLE, rules=RULES)["quote"]
    fl = calculate_quote([{"service_id": "AD-DE", "labor_category": "Data Engineer", "hours": 10}], sector="state",
                         rates_path=SAMPLE, rules=RULES)["quote"]
    assert fl.lines[0].unit_price_usd == round(79.8336 * 1.01, 2)
    assert fl.lines[0].unit_price_usd > base.lines[0].unit_price_usd
    assert any("MyFloridaMarketPlace" in a for a in fl.assumptions)


def test_fee_override_changes_price():
    a = calculate_quote([{"service_id": "AD-SW", "labor_category": "Software Developer", "hours": 10}],
                        rates_path=SAMPLE, rules=RULES)["quote"]
    b = calculate_quote([{"service_id": "AD-SW", "labor_category": "Software Developer", "hours": 10}],
                        fee_override=5, rates_path=SAMPLE, rules=RULES)["quote"]
    assert b.total_usd < a.total_usd


def test_missing_rate_needs_rate():
    res = calculate_quote([{"service_id": "AD-DE", "labor_category": "Quantum Wizard", "hours": 10}],
                          rates_path=SAMPLE, rules=RULES)
    q = res["quote"]
    assert not q.complete and q.lines[0].status == "NEEDS_RATE" and q.total_usd is None
    assert any("Quantum Wizard" in m for m in q.missing_costs)


def test_package_lines_use_list_prices():
    q = calculate_quote([{"service_id": "RD-WEB", "package_id": "RD-PKG-WEB", "months": 12}], sector="private",
                        rates_path=SAMPLE, rules=RULES)["quote"]
    assert q.lines[0].unit_price_usd == 99 and q.lines[0].line_total_usd == 1188
    assert q.lines[1].line_total_usd == 499  # one-time build fee
    assert q.total_usd == 1687


def test_real_rate_card_is_estimated_until_confirmed():
    rates = load_rates(RATES)
    assert rates and all(r["direct_rate_usd"] for r in rates.values())
    assert not any(r["verified"] for r in rates.values())
    q = calculate_quote([{"service_id": "AD-DE", "labor_category": "Data Engineer", "hours": 10}], rules=RULES)["quote"]
    assert q.complete and not q.rates_verified


def test_empty_quote_is_incomplete():
    q = calculate_quote([], rates_path=SAMPLE, rules=RULES)["quote"]
    assert q.complete is False and q.total_usd is None


def test_bad_hours_rejected():
    with pytest.raises(ValueError):
        calculate_quote([{"service_id": "AD-DE", "labor_category": "Data Engineer", "hours": 0}], rates_path=SAMPLE,
                        rules=RULES)


def test_market_check_notes_high_rates():
    market = lambda cat: {"p25": 40.0, "median": 50.0, "p75": 60.0, "n": 30}  # noqa: E731
    res = calculate_quote([{"service_id": "AD-DE", "labor_category": "Data Engineer", "hours": 10}],
                          rates_path=SAMPLE, rules=RULES, market=market)
    assert "above the 75th percentile" in res["quote"].market_check[0]
    assert any("above the 75th" in f for f in res["flags"])


def test_calc_percentiles_and_offline_failure(tmp_path, monkeypatch):
    from raya_tender import settings
    monkeypatch.setattr(settings, "FOUND", tmp_path)
    assert percentiles([10, 20, 30, 40, 50]) == {"p25": 20, "median": 30, "p75": 40, "n": 5}
    assert percentiles([1, 2]) is None

    def down(keyword, page):
        raise OSError("offline")
    assert market_rates("Data Engineer", getter=down) is None

    def fake(keyword, page):
        return {"hits": {"hits": [{"_source": {"current_price": p, "business_size": "S"}} for p in range(100, 110)]
                         + [{"_source": {"current_price": 999, "business_size": "O"}}]}}
    stats = market_rates("Data Engineer", getter=fake)
    assert stats["n"] == 10 and stats["median"] == 104 and stats["keyword"] == "data engineer"
