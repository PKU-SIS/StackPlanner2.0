"""Explicit reductions retain their distinct price basis and original rates."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from bid_audit import price_rules
from bid_audit.discount_quotes import parse_discount_pair


def fixture(tmp_path, kind="下浮率(%)", rate="3.00"):
    docs = [{"id": n, "role": r, "sha256": n, "_path": tmp_path / (n + ".pdf"), "round": "1", "lot": "2", "bidder": "合成供应商甲"} for n, r in [("detail", "quote_detail"), ("opening", "quote_opening")]]
    ctx = SimpleNamespace(cache=tmp_path, warnings=[], documents=lambda *roles: [d for d in docs if d["role"] in roles], evidence=lambda *a, **k: {"document_id": a[0]["id"], "physical_page": a[1]})
    common = {"source_project_id": "SYN-FOOD", "source_bidder": "合成供应商甲", "source_lot": "2", "currency": "CNY"}
    dt = {**common, "rows": [{"cells": {"品目号": "2-1", "序号": "1", "服务名称": "配送服务", "单价": "123000.00", "数量": "1(批)", kind: rate, "总价": "123000.00"}, "page": 1, "table_bbox": [0, 0, 100, 100], "row": 1}]}
    ot = {**common, "rows": [{"cells": {kind: rate, "服务期": "一年"}, "page": 1, "table_bbox": [0, 0, 100, 100], "row": 1}]}
    return ctx, docs, dt, ot


def test_reduction_is_not_discount_or_imputed_money(tmp_path):
    c, d, dt, ot = fixture(tmp_path)
    out = parse_discount_pair(c, *d, dt, ot)
    assert out["price_basis"] == "reduction_percent" and out["reduction_percent"] == "3.00"
    assert out["rate_header"] == "下浮率(%)" and "discount_percent" not in out
    assert "total_yuan" not in out and "total_cents" not in out
    assert out["reference_items"][0]["reference_total_yuan"] == "123000.00"
    assert out["reference_items"][0]["quote_amount_verified"] is False


@pytest.mark.parametrize("rate", ["0.00", "100.00"])
def test_reduction_endpoints_preserved_without_complement(tmp_path, rate):
    c, d, dt, ot = fixture(tmp_path, rate=rate)
    assert parse_discount_pair(c, *d, dt, ot)["reduction_percent"] == rate


@pytest.mark.parametrize("mutation", ["mismatch", "mixed", "invalid", "wrong_detail_basis"])
def test_reduction_ambiguity_rejected(tmp_path, mutation):
    c, d, dt, ot = fixture(tmp_path)
    if mutation == "mismatch":
        dt["rows"][0]["cells"]["下浮率(%)"] = "4.00"
    elif mutation == "mixed":
        ot["rows"][0]["cells"]["折扣(%)"] = "97.00"
    elif mutation == "invalid":
        ot["rows"][0]["cells"]["下浮率(%)"] = "101.00"
    else:
        dt["rows"][0]["cells"]["折扣(%)"] = dt["rows"][0]["cells"].pop("下浮率(%)")
    with pytest.raises(ValueError):
        parse_discount_pair(c, *d, dt, ot)


def test_reduction_quotes_statistics_and_reference_price_exclusion(tmp_path, monkeypatch):
    c, d, dt, ot = fixture(tmp_path)
    monkeypatch.setattr(price_rules, "quote_table", lambda ctx, doc: dt if doc["role"] == "quote_detail" else ot)
    assert price_rules.quotes(c) == []
    assert c._reduction_quotes[0]["reduction_percent"] == "3.00" and not c._discount_quotes
    a = deepcopy(c._reduction_quotes[0])
    b = deepcopy(a)
    b.update(bidder="合成供应商乙", reduction_percent="5.00")

    def quotes(ctx):
        ctx._discount_quotes = []
        ctx._reduction_quotes = [a, b]
        return []

    monkeypatch.setattr(price_rules, "quotes", quotes)
    r = price_rules.m13(c)
    f = next(f for f in r["findings"] if f["kind"] == "descriptive_reduction_statistics")
    assert f["price_basis"] == "reduction_percent" and f["pairwise_gaps"][0]["gap_percentage_points"] == "2.00"
    assert "total_yuan" not in str(f) and "discount_percent" not in str(f)
    assert not price_rules.m14(c)["findings"]
    r = price_rules.m15(c)
    assert not r["findings"] and r["not_applicable_pairs"][0]["eligibility_status"] == "not_applicable"


def test_different_percentage_bases_not_combined_or_cross_round_compared(tmp_path, monkeypatch):
    c, d, dt, ot = fixture(tmp_path)
    a = parse_discount_pair(c, *d, dt, ot)
    c2, d2, dt2, ot2 = fixture(tmp_path, "折扣(%)", "3.00")
    b = parse_discount_pair(c2, *d2, dt2, ot2)
    b["bidder"] = "合成供应商乙"

    def quotes(ctx):
        ctx._discount_quotes = [b]
        ctx._reduction_quotes = [a]
        return []

    monkeypatch.setattr(price_rules, "quotes", quotes)
    assert not price_rules.m13(c)["findings"]
    b.update(bidder=a["bidder"], round="2")
    assert not price_rules.m14(c)["findings"]


def test_opening_reduction_header_recognized(tmp_path, monkeypatch):
    c, d, dt, ot = fixture(tmp_path)
    c.pages = lambda doc: [{"page": 1, "text": "项目编号：SYN-FOOD\n投标人名称：合成供应商甲\n第 (2) 采购包"}]

    class Table:
        bbox = (0, 0, 100, 100)

        def extract(self):
            return [["下浮率（%）", "服务期"], ["3.00", "一年"]]

    class Page:
        def find_tables(self):
            return [Table()]

        def close(self):
            pass

    class PDF:
        pages = [Page()]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(price_rules, "open_pdf", lambda p: PDF())
    monkeypatch.setattr(price_rules, "clean_page", lambda p: p)
    assert price_rules.quote_table(c, d[1])["rows"][0]["cells"]["下浮率(%)"] == "3.00"


@pytest.mark.parametrize("second,delta,unchanged", [("5.00", "2.00", False), ("3.00", "0.00", True)])
def test_cross_round_reduction_uses_its_own_rate_field(tmp_path, monkeypatch, second, delta, unchanged):
    c, d, dt, ot = fixture(tmp_path)
    a = parse_discount_pair(c, *d, dt, ot)
    b = deepcopy(a)
    b.update(round="2", reduction_percent=second)

    def quotes(ctx):
        ctx._discount_quotes = []
        ctx._reduction_quotes = [a, b]
        return []

    monkeypatch.setattr(price_rules, "quotes", quotes)
    f = price_rules.m14(c)["findings"][0]
    assert f["kind"] == "cross_round_reduction_observation"
    assert f["delta_percentage_points"] == delta
    assert f["unchanged"] is unchanged
    assert "discount_a_percent" not in f


@pytest.mark.parametrize("rule", ["M13", "M14", "M15"])
def test_actual_general_quality_profile_preserves_percentage_guidance(rule):
    from app.experiments.collusion_audit.profile import CollusionProfile

    profile = CollusionProfile.__new__(CollusionProfile)
    profile.rule_id = rule
    profile.general_quality = True
    profile.report_format = "html"
    text = profile.quality_guidance()
    assert "reduction_quotes" in text and "下浮率" in text
    assert "不同计价口径不可合并比较" in text
