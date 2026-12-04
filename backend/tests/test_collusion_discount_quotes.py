"""Rate quotes must not be treated as currency totals or shared unit prices."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from bid_audit import price_rules
from bid_audit.discount_quotes import parse_discount_pair


def tables(rate="94.00", opening="94.00"):
    common = {"source_project_id": "SYN-RATE", "source_bidder": "合成客运公司", "source_lot": "3", "currency": "CNY"}
    return (
        {**common, "rows": [{"cells": {"品目号": "3-1", "序号": "1", "服务名称": "通勤服务", "单价": "3,000,000.00", "数量": "1.00 (项)", "折扣(%)": rate, "总价": "3,000,000.00"}, "page": 1, "table_bbox": [0, 0, 100, 100], "row": 1}]},
        {**common, "rows": [{"cells": {"折扣(%)": opening, "服务期": "36月"}, "page": 1, "table_bbox": [0, 0, 100, 100], "row": 1}]},
    )


def context(tmp_path):
    docs = [{"id": name, "role": role, "sha256": name, "_path": tmp_path / (name + ".pdf"), "round": "1", "lot": "3", "bidder": "合成客运公司"} for name, role in [("detail", "quote_detail"), ("opening", "quote_opening")]]
    return SimpleNamespace(cache=tmp_path, warnings=[], documents=lambda *roles: [d for d in docs if d["role"] in roles], evidence=lambda *a, **k: "real-source-pointer"), docs


def test_discount_pair_preserves_reference_amount_and_never_invents_monetary_quote(tmp_path):
    ctx, docs = context(tmp_path)
    dt, ot = tables()
    out = parse_discount_pair(ctx, *docs, dt, ot)
    assert out["discount_percent"] == "94.00" and out["price_basis"] == "discount_percent"
    assert "total_cents" not in out and "total_yuan" not in out
    assert out["reference_items"][0]["reference_total_yuan"] == "3000000.00"
    assert out["reference_items"][0]["quote_amount_verified"] is False


@pytest.mark.parametrize("rate,opening", [("94.00", "95.00"), ("101", "101"), ("-1", "-1"), ("94元", "94元")])
def test_ambiguous_or_invalid_discount_is_not_coerced(tmp_path, rate, opening):
    ctx, docs = context(tmp_path)
    dt, ot = tables(rate, opening)
    with pytest.raises(ValueError):
        parse_discount_pair(ctx, *docs, dt, ot)


def test_quotes_recognize_rate_basis_and_m13_reports_percentage_points(tmp_path, monkeypatch):
    ctx, docs = context(tmp_path)
    dt, ot = tables()
    monkeypatch.setattr(price_rules, "quote_table", lambda c, d: dt if d["role"] == "quote_detail" else ot)
    assert price_rules.quotes(ctx) == []
    assert ctx._discount_quotes[0]["discount_percent"] == "94.00"
    other = deepcopy(ctx._discount_quotes[0])
    other.update(bidder="另一合成公司", discount_percent="86.00")

    def rates(_):
        ctx._discount_quotes = [parse_discount_pair(ctx, *docs, dt, ot), other]
        return []

    monkeypatch.setattr(price_rules, "quotes", rates)
    out = price_rules.m13(ctx)
    assert out["status"] == "ok" and len(out["discount_quotes"]) == 2
    f = next(f for f in out["findings"] if f["kind"] == "descriptive_discount_statistics")
    assert f["pairwise_gaps"][0]["gap_percentage_points"] == "8.00"
    assert "gap_yuan" not in str(f) and "total_yuan" not in str(f)
    assert out["records"] == []


def test_m14_single_round_and_m15_discount_base_are_not_fabricated_prices(tmp_path, monkeypatch):
    ctx, docs = context(tmp_path)
    dt, ot = tables()
    r = parse_discount_pair(ctx, *docs, dt, ot)
    other = deepcopy(r)
    other.update(bidder="另一合成公司", discount_percent="86.00")

    def rates(_):
        ctx._discount_quotes = [r, other]
        return []

    monkeypatch.setattr(price_rules, "quotes", rates)
    a = price_rules.m14(ctx)
    b = price_rules.m15(ctx)
    assert not a["findings"] and len(a["discount_quotes"]) == 2
    assert not b["findings"] and b["not_applicable_pairs"][0]["eligibility_status"] == "not_applicable"
    assert "base" in b["not_applicable_pairs"][0]["reason"]


def test_opening_discount_header_is_read_as_discount_not_total(tmp_path, monkeypatch):
    ctx, docs = context(tmp_path)
    doc = docs[1]
    ctx.pages = lambda d: [{"page": 1, "text": "项目编号：SYN-RATE\n投标人名称：合成客运公司\n第 (3) 采购包"}]

    class Table:
        bbox = (0, 0, 100, 100)

        def extract(self):
            return [["折扣（%）", "服务期"], ["94.00", "36月"]]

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
    assert price_rules.quote_table(ctx, doc)["rows"][0]["cells"]["折扣(%)"] == "94.00"
