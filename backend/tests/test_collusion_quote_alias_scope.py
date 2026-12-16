"""Percent header aliases and source-grounded reconciliation of unlabeled opening lots."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from bid_audit import price_rules
from bid_audit.discount_quotes import parse_discount_pair


def fixture(tmp_path, detail_header="折扣率(%)", opening_header="综合折扣率(%)"):
    docs = [
        {
            "id": key,
            "role": role,
            "sha256": key,
            "_path": tmp_path / (key + ".pdf"),
            "round": "1",
            "lot": "3",
            "bidder": "合成监理公司",
        }
        for key, role in [
            ("detail", "quote_detail"),
            ("opening", "quote_opening"),
            ("main", "bid"),
        ]
    ]
    context = SimpleNamespace(
        cache=tmp_path,
        warnings=[],
        documents=lambda *roles: [d for d in docs if d["role"] in roles],
        pages=lambda d: [
            {
                "page": 1,
                "text": "采购项目编号：SYN-PRICE\n所投采购包：第3包\n合成监理公司",
            }
        ],
        evidence=lambda d, p, quote="", **kw: {
            "document_id": d["id"],
            "page": p,
            "quote": quote,
            **kw,
        },
    )
    common = {
        "source_project_id": "SYN-PRICE",
        "source_bidder": "合成监理公司",
        "source_lot": "3",
        "currency": "CNY",
    }
    detail = {
        **common,
        "rows": [
            {
                "page": 1,
                "table_bbox": [0, 0, 100, 100],
                "row": 1,
                "cells": {
                    "品目号": "3-1",
                    "序号": "1",
                    "服务名称": "信息系统监理服务",
                    "单价": "4000000.00",
                    "数量": "1.00(项)",
                    "总价": "4000000.00",
                    detail_header: "70.00",
                },
            }
        ],
    }
    opening = {
        **common,
        "rows": [
            {
                "page": 1,
                "table_bbox": [0, 0, 100, 100],
                "row": 1,
                "cells": {
                    "采购项目名称/包名称": "合成采购项目/信息系统监理服务",
                    opening_header: "70.00",
                },
            }
        ],
    }
    return context, docs, detail, opening


@pytest.mark.parametrize("header", ["折扣(%)", "折扣率(%)", "综合折扣率(%)"])
def test_percent_aliases_preserve_original_cells_and_basis(tmp_path, header):
    context, docs, detail, opening = fixture(tmp_path, opening_header=header)
    result = parse_discount_pair(context, *docs[:2], detail, opening)
    assert result["price_basis"] == "discount_percent"
    assert result["discount_percent"] == "70.00"
    assert result["reference_items"][0]["cells"]["折扣率(%)"] == "70.00"
    assert result["rate_header"] == header
    assert "total_yuan" not in result


def test_missing_opening_lot_requires_detail_item_and_original_cover(tmp_path, monkeypatch):
    context, docs, detail, opening = fixture(tmp_path)
    opening["source_lot"] = None
    monkeypatch.setattr(
        price_rules,
        "quote_table",
        lambda c, d: deepcopy(detail if d["role"] == "quote_detail" else opening),
    )
    assert price_rules.quotes(context) == []
    result = context._discount_quotes[0]
    assert result["lot"] == "3"
    assert result["validation"]["opening_lot_resolution"]["printed_opening_lot"] is None
    assert result["validation"]["opening_lot_resolution"]["resolved_lot"] == "3"
    assert result["validation"]["opening_lot_resolution"]["evidence"]


@pytest.mark.parametrize(
    "change",
    [
        "wrong_cover_project",
        "wrong_cover_lot",
        "wrong_opening_service",
        "explicit_wrong_opening_lot",
    ],
)
def test_missing_lot_never_uses_folder_or_manifest_alone(tmp_path, monkeypatch, change):
    context, docs, detail, opening = fixture(tmp_path)
    opening["source_lot"] = None
    if change == "wrong_cover_project":
        context.pages = lambda d: [{"page": 1, "text": "采购项目编号：OTHER\n所投采购包：第3包"}]
    elif change == "wrong_cover_lot":
        context.pages = lambda d: [{"page": 1, "text": "采购项目编号：SYN-PRICE\n所投采购包：第4包"}]
    elif change == "wrong_opening_service":
        opening["rows"][0]["cells"]["采购项目名称/包名称"] = "合成采购项目/另一包服务"
    else:
        opening["source_lot"] = "4"
    monkeypatch.setattr(
        price_rules,
        "quote_table",
        lambda c, d: deepcopy(detail if d["role"] == "quote_detail" else opening),
    )
    with pytest.raises(ValueError):
        price_rules.quotes(context)


def test_discount_and_reduction_aliases_must_not_be_pooled(tmp_path):
    context, docs, detail, opening = fixture(tmp_path, opening_header="下浮率(%)")
    with pytest.raises(ValueError):
        parse_discount_pair(context, *docs[:2], detail, opening)
