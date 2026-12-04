"""Legacy procurement labels must preserve quote identity and price arithmetic."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from bid_audit import price_rules
from bid_audit.core import digest, dump


def fixture_context(
    tmp_path,
    monkeypatch,
    *,
    form="",
    currency="人民币/元",
    project_header="采购编号：SYN-\n2042",
    line_total="24.00",
    opening_total="24.00",
):
    common = project_header + "\n项目名称：合成设备采购\n投标人名称：示例设备有限公司\n包号：7\n"
    texts = {
        "detail.pdf": common + f"货币及单位：{currency}\n" + form,
        "opening.pdf": common,
    }
    tables = {
        "detail.pdf": [
            ["品目号", "序号", "货物名称", "规格型号", "单价", "数量", "总价"],
            ["7-1", "1", "合成设备", "TEST", "12.00", "2.00 (台)", line_total],
        ],
        "opening.pdf": [["投标报价（元）", "交货或服务期"], [opening_total, "30天"]],
    }

    class Table:
        bbox = (0, 0, 100, 100)

        def __init__(self, name):
            self.name = name

        def extract(self):
            return tables[self.name]

    class Page:
        def __init__(self, name):
            self.name = name

        def find_tables(self):
            return [Table(self.name)]

        def close(self):
            pass

    class PDF:
        def __init__(self, name):
            self.pages = [Page(name)]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(price_rules, "open_pdf", lambda p: PDF(Path(p).name))
    monkeypatch.setattr(price_rules, "clean_page", lambda p: p)
    docs = [
        {
            "id": name,
            "role": role,
            "sha256": name,
            "_path": tmp_path / name,
            "round": "1",
            "lot": "7",
            "bidder": "示例设备有限公司",
        }
        for name, role in [
            ("detail.pdf", "quote_detail"),
            ("opening.pdf", "quote_opening"),
        ]
    ]
    ctx = SimpleNamespace(
        cache=tmp_path,
        pages=lambda d: [{"page": 1, "text": texts[d["_path"].name]}],
        documents=lambda *roles: [d for d in docs if d["role"] in roles],
        evidence=lambda *args, **kwargs: "synthetic-evidence",
        warnings=[],
    )
    return ctx, docs


def test_legacy_quote_pair_accepts_explicit_currency_without_form_and_preserves_wrapped_id(tmp_path, monkeypatch):
    ctx, docs = fixture_context(tmp_path, monkeypatch)
    result = price_rules.quotes(ctx)
    assert result[0]["source_project_id"] == "SYN-2042"
    assert result[0]["total_cents"] == 2400
    assert result[0]["items"][0]["quantity"] == "2.00"
    assert result[0]["items"][0]["unit"] == "台"
    assert all(result[0]["validation"].values())


@pytest.mark.parametrize("label", ["项目编号", "采购编号"])
def test_project_identifier_labels_preserve_existing_explicit_total_price_format(tmp_path, monkeypatch, label):
    ctx, docs = fixture_context(
        tmp_path,
        monkeypatch,
        project_header=label + "：SYN-2042",
        form="价款形式：总价",
    )
    assert price_rules.quote_table(ctx, docs[0])["source_project_id"] == "SYN-2042"


@pytest.mark.parametrize("form", ["价款形式：单价", "价款形式：费率", "价款形式：其他"])
def test_legacy_support_does_not_accept_explicit_non_total_price_form(tmp_path, monkeypatch, form):
    ctx, docs = fixture_context(tmp_path, monkeypatch, form=form)
    with pytest.raises(ValueError, match="total-price convention"):
        price_rules.quote_table(ctx, docs[0])


@pytest.mark.parametrize("currency", ["美元/元", "人民币/万元", ""])
def test_legacy_support_does_not_guess_currency_or_amount_unit(tmp_path, monkeypatch, currency):
    ctx, docs = fixture_context(tmp_path, monkeypatch, currency=currency)
    with pytest.raises(ValueError, match="total-price convention"):
        price_rules.quote_table(ctx, docs[0])


def test_conflicting_project_and_procurement_identifiers_are_rejected(tmp_path, monkeypatch):
    ctx, docs = fixture_context(
        tmp_path,
        monkeypatch,
        form="价款形式：总价",
        project_header="项目编号：SYN-2042\n采购编号：OTHER-99",
    )
    with pytest.raises(ValueError, match="ambiguous project/bidder/lot identity"):
        price_rules.quote_table(ctx, docs[0])


@pytest.mark.parametrize(
    ("line_total", "opening_total", "error"),
    [("23.00", "23.00", "unit_price"), ("24.00", "25.00", "detail sum")],
)
def test_legacy_quotes_still_require_line_and_opening_arithmetic(tmp_path, monkeypatch, line_total, opening_total, error):
    ctx, docs = fixture_context(tmp_path, monkeypatch, line_total=line_total, opening_total=opening_total)
    with pytest.raises(ValueError, match=error):
        price_rules.quotes(ctx)


def test_previous_quote_cache_cannot_hide_non_total_price_form(tmp_path, monkeypatch):
    ctx, docs = fixture_context(tmp_path, monkeypatch, form="价款形式：单价")
    dump(
        tmp_path / (digest((docs[0]["sha256"] + "quotes-v6").encode()) + ".quotes.json"),
        {"source_lot": "7", "rows": []},
    )
    with pytest.raises(ValueError, match="total-price convention"):
        price_rules.quote_table(ctx, docs[0])
