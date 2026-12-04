"""Source-bound continuation and provenance regressions using synthetic projects."""

from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


def block(text, page):
    return {"text": text, "raw": text, "page": page, "physical_pages": [page], "chunk_ids": [], "source_channel": "original_text"}


@pytest.mark.parametrize("heading", ["十七、《商务条件响应表》（存在正偏离）", "第十八章《技术和服务要求响应表》", "二十、商务响应表（无偏离）"])
def test_response_heading_ends_historical_contract_scope(heading):
    from bid_audit.quality_signals import material_lineage

    rows = [block("合同编号：OLD-01\n甲方：某共同客户\n乙方：甲公司", 10), block(heading, 25), block("无偏离。", 26)]
    got = material_lineage(rows, {"page": 26})
    assert got["material_role"] == "current_response_heading"
    assert got["anchor_page"] == 25
    assert got["current_procurement_scope_verified"] is False


def test_explicit_party_table_is_a_contract_source_locator_not_private_origin_proof():
    from bid_audit.quality_signals import material_lineage

    text = "<table><tr><td>甲方</td><td>某共同客户</td><td>乙方</td><td>甲公司</td></tr><tr><td>联系地址</td><td>甲路</td><td>联系地址</td><td>乙路</td></tr></table>"
    got = material_lineage([block(text, 3), block("双方验收后银行转账。", 4)], {"page": 4})
    assert got["material_role"] == "contract_attachment_identity"
    assert "某共同客户" in got["anchor_quote"]
    assert not got["current_procurement_scope_verified"]


def test_catalogue_and_prose_are_not_response_boundaries():
    from bid_audit.quality_signals import material_lineage

    rows = [block("合同编号：OLD-01\n甲方：客户\n乙方：甲公司", 2), block("目录\n十七、《商务条件响应表》......25", 20), block("按商务响应表规定执行", 21)]
    assert material_lineage(rows, {"page": 22})["anchor_page"] == 2


class Context:
    def __init__(self, chunks):
        self.docs = [{"id": "b", "role": "bid", "bidder": "供应商甲"}]
        self.derived_sources = {"b": {"chunks": chunks}}
        self.warnings = []

    def documents(self, *roles):
        return [d for d in self.docs if d["role"] in roles]

    def pages(self, doc):
        return []

    def evidence(self, doc, page, quote, **extra):
        return {"document_id": doc["id"], "page": page, "quote": quote, **extra}


def chunk(body, page):
    return {"id": f"c{page}", "content": "[分项报价表]\n" + body, "positions": [[page, 0, 1, 0, 1]]}


def table(rows):
    return "<table>" + "".join("<tr>" + "".join("<td>" + v + "</td>" for v in row) + "</tr>" for row in rows) + "</table>"


HEADER = ["序号", "服务名称", "单价", "数量", "总价"]


def observe(chunks):
    from bid_audit.price_sources import price_context

    return price_context(Context(chunks), {"metrics": {}})["configuration_observations"]


def test_headerless_adjacent_numbered_rows_and_printed_total_are_preserved_and_summed():
    chunks = [chunk(table([HEADER, ["1", "调研", "10.10", "1", "10.10"], ["2", "开发", "20.20", "1", "20.20"]]), 8), chunk(table([["3", "测试", "30.30", "1", "30.30"], ["合计", "", "", "", "60.60"]]), 9)]
    before = deepcopy(chunks)
    got = observe(chunks)
    assert len(got) == 1
    assert got[0]["rows"][-2][1] == "测试"
    assert got[0]["source_pages"] == [8, 9]
    assert len(got[0]["evidence"]) == 2
    calc = got[0]["amount_arithmetic"]
    assert calc["computed_row_sum"] == "60.60"
    assert calc["printed_total"] == "60.60" and calc["difference"] == "0.00"
    assert calc["numbered_rows_contiguous"] is True and calc["printed_total_present"] is True
    assert calc["risk_verdict"] is None
    assert chunks == before


def test_single_page_without_printed_total_is_not_a_complete_quotation():
    got = observe([chunk(table([HEADER, ["1", "调研", "10.10", "1", "10.10"]]), 8)])[0]
    assert got["amount_arithmetic"]["computed_row_sum"] == "10.10"
    assert got["amount_arithmetic"]["continuation_check_required"] is True
    assert got["amount_arithmetic"]["printed_total"] is None


@pytest.mark.parametrize("page,ordinal", [(12, "2"), (9, "4"), (9, "1")])
def test_nonadjacent_or_nonconsecutive_table_is_not_silently_merged(page, ordinal):
    got = observe([chunk(table([HEADER, ["1", "调研", "10.10", "1", "10.10"]]), 8), chunk(table([[ordinal, "另一项", "20.20", "1", "20.20"]]), page)])
    assert len(got) == 1 and len(got[0]["rows"]) == 1
    assert got[0]["amount_arithmetic"]["continuation_check_required"]


def test_unreadable_amount_is_not_treated_as_zero():
    got = observe([chunk(table([HEADER, ["1", "调研", "10.10", "1", "10.10"], ["2", "开发", "待核", "1", "待核"], ["合计", "", "", "", "60.60"]]), 8)])[0]
    calc = got["amount_arithmetic"]
    assert calc["computed_row_sum"] is None and calc["difference"] is None
    assert calc["all_amount_cells_readable"] is False


def test_current_guidance_preserves_anomalies_and_requires_source_and_complete_table():
    from app.experiments.collusion_audit.quality_guidance import guidance

    assert "已读异常交接" in guidance("M02")
    assert "共同客户" in guidance("M01") and "零命中" in guidance("M01")
    assert "amount_arithmetic" in guidance("M13") and "续页" in guidance("M13")
