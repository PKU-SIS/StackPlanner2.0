"""Explicit discount quotes; reference amounts are never actual bid prices."""

import re
from collections import defaultdict
from decimal import Decimal
from itertools import combinations

from .core import norm

HEADER = "折扣(%)"
RATE_BASES = {
    HEADER: "discount_percent",
    "折扣率(%)": "discount_percent",
    "综合折扣率(%)": "discount_percent",
    "下浮率(%)": "reduction_percent",
}


def percent(value):
    text = norm(value)
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,6})?%?", text):
        raise ValueError("Unsupported explicit discount percentage")
    result = Decimal(text.rstrip("%"))
    if not 0 <= result <= 100:
        raise ValueError("Discount percentage outside 0..100")
    return result


def parse_discount_pair(ctx, detail, opening, dt, ot):
    from .price_rules import money, yuan

    if len(ot["rows"]) != 1:
        raise ValueError("Discount opening must contain exactly one lot row")
    first = ot["rows"][0]
    headers = [h for h in RATE_BASES if h in first["cells"]]
    if len(headers) != 1:
        raise ValueError("Exactly one explicit percentage price basis is required")
    header = headers[0]
    basis = RATE_BASES[header]
    rate = percent(first["cells"][header])
    refs = []
    for row in dt["rows"]:
        cells = row["cells"]
        detail_headers = [h for h in RATE_BASES if h in cells]
        if (
            len(detail_headers) != 1
            or RATE_BASES[detail_headers[0]] != basis
            or percent(cells[detail_headers[0]]) != rate
        ):
            raise ValueError("Opening/detail discount differs or is missing")
        q = re.fullmatch(r"(\d+(?:\.\d+)?)\(([^()]+)\)", norm(cells["数量"]))
        if not q or Decimal(q[1]) <= 0:
            raise ValueError("Invalid discount reference quantity/unit")
        unit, total = money(cells["单价"]), money(cells["总价"])
        if Decimal(unit) * Decimal(q[1]) != total:
            raise ValueError("Discount reference unit_price * quantity != line_total")
        refs.append(
            {
                "source_item_id": norm(cells.get("品目号")),
                "source_sequence": norm(cells.get("序号")),
                "service": norm(cells.get("服务名称") or cells.get("货物名称")),
                "quantity": q[1],
                "unit": q[2],
                "reference_unit_yuan": yuan(unit),
                "reference_total_yuan": yuan(total),
                "quote_amount_verified": False,
                "cells": cells,
                "evidence": ctx.evidence(
                    detail,
                    row["page"],
                    table_bbox=row["table_bbox"],
                    table_row=row["row"],
                    cells=cells,
                ),
            }
        )
    if not refs:
        raise ValueError("No discount detail records")
    return {
        "bidder": detail["bidder"],
        "round": detail["round"],
        "lot": detail["lot"],
        "source_project_id": dt["source_project_id"],
        "currency": dt["currency"],
        "price_basis": basis,
        "rate_header": header,
        basis: format(rate, "f"),
        "reference_items": refs,
        "opening_evidence": ctx.evidence(
            opening, first["page"], table_bbox=first["table_bbox"], cells=first["cells"]
        ),
        "validation": {
            "identities_match": True,
            "discount_pair_matches": True,
            "reference_line_arithmetic_matches": True,
        },
        "limitation": (
            "Printed percentage basis is preserved without inversion: reduction is not payable discount. Reference amounts are pricing bases, not verified actual monetary quotes. No effective amount or tender ceiling is inferred."
        ),
    }


def enrich_discount_results(ctx, rule_id, data):
    discounts = getattr(ctx, "_discount_quotes", [])
    reductions = getattr(ctx, "_reduction_quotes", [])
    rows = [*discounts, *reductions]
    if not rows:
        return data
    data["discount_quotes"] = discounts
    data["metrics"]["validated_discount_quotes"] = len(discounts)
    if reductions:
        data["reduction_quotes"] = reductions
        data["metrics"]["validated_reduction_quotes"] = len(reductions)
    data.setdefault("limitations", []).append(
        "Discount and reduction are distinct printed percentage bases; never invert or pool them. Rate gaps are percentage points. "
        "Reference base amounts must not be represented as actual monetary bid totals or collusive identical unit prices. Basis comparability requires source review."
    )
    groups = defaultdict(list)
    for row in rows:
        groups[
            (row["round"], row["lot"], row["source_project_id"], row["price_basis"])
        ].append(row)
    if rule_id == "M13":
        for (rnd, lot, project, basis), rr in groups.items():
            if len(rr) < 2:
                continue
            rr = sorted(rr, key=lambda r: Decimal(r[basis]))
            rates = [Decimal(r[basis]) for r in rr]
            data["findings"].append(
                {
                    "kind": "descriptive_discount_statistics"
                    if basis == "discount_percent"
                    else "descriptive_reduction_statistics",
                    "price_basis": basis,
                    "round": rnd,
                    "lot": lot,
                    "source_project_id": project,
                    "rate_unit": "percent",
                    "statistics": {
                        "n": len(rr),
                        "minimum_percent": str(min(rates)),
                        "maximum_percent": str(max(rates)),
                        "range_percentage_points": str(max(rates) - min(rates)),
                        "all_equal": len(set(rates)) == 1,
                    },
                    "sorted_quotes": [
                        {"bidder": r["bidder"], basis: r[basis]} for r in rr
                    ],
                    "pairwise_gaps": [
                        {
                            "bidder_a": a["bidder"],
                            "bidder_b": b["bidder"],
                            "gap_percentage_points": str(
                                abs(Decimal(a[basis]) - Decimal(b[basis]))
                            ),
                        }
                        for a, b in combinations(rr, 2)
                    ],
                    "basis_comparability_verified": False,
                    "evidence": [r["opening_evidence"] for r in rr],
                }
            )
        if data["findings"]:
            data["status"] = "ok"
    elif rule_id == "M14":
        for a, b in combinations(rows, 2):
            if (
                a["bidder"] != b["bidder"]
                or a["lot"] != b["lot"]
                or a["round"] == b["round"]
                or a["price_basis"] != b["price_basis"]
            ):
                continue
            basis = a["price_basis"]
            data["findings"].append(
                {
                    "kind": "cross_round_discount_observation"
                    if basis == "discount_percent"
                    else "cross_round_reduction_observation",
                    "price_basis": basis,
                    "bidder": a["bidder"],
                    "lot": a["lot"],
                    "round_a": a["round"],
                    "round_b": b["round"],
                    (
                        "discount_a_percent"
                        if basis == "discount_percent"
                        else "reduction_a_percent"
                    ): a[basis],
                    (
                        "discount_b_percent"
                        if basis == "discount_percent"
                        else "reduction_b_percent"
                    ): b[basis],
                    "delta_percentage_points": str(
                        Decimal(b[basis]) - Decimal(a[basis])
                    ),
                    "unchanged": Decimal(a[basis]) == Decimal(b[basis]),
                    "basis_comparability_verified": False,
                    "evidence": [a["opening_evidence"], b["opening_evidence"]],
                }
            )
        if data["findings"]:
            data["status"] = "ok"
    else:
        for rr in groups.values():
            for a, b in combinations(rr, 2):
                data["not_applicable_pairs"].append(
                    {
                        "bidder_a": a["bidder"],
                        "bidder_b": b["bidder"],
                        "round": a["round"],
                        "lot": a["lot"],
                        "comparable_items": 0,
                        "eligibility_status": "not_applicable",
                        "reason": "Percentage quotes: shared reference base amounts are not verified offered unit prices",
                        "evidence": [a["opening_evidence"], b["opening_evidence"]],
                    }
                )
        if not data["records"] and data["not_applicable_pairs"]:
            data["status"] = "not_applicable"
    if rule_id == "M14":
        data["metrics"]["comparisons"] = len(data["findings"])
        data["metrics"]["unchanged_comparisons"] = sum(
            bool(f.get("unchanged")) for f in data["findings"]
        )
    if rule_id == "M15":
        data["metrics"]["inapplicable_pairs"] = len(data["not_applicable_pairs"])
    return data
