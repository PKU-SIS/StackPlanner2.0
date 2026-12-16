"""M06 must recover transformed certificates without inventing image identity."""

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageOps


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    Image.init()
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


def certificate():
    image = Image.new("RGB", (440, 650), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((30, 25, 410, 625), outline="black", width=2)
    draw.text((85, 65), "BUSINESS PERMIT", fill="black")
    draw.text((50, 150), "OWNER: SYNTHETIC COMPANY", fill="black")
    draw.text((50, 190), "PERMIT: XU98765432101234", fill="black")
    for n in range(11):
        y = 240 + n * 23
        draw.text((50, y), f"Record {n}: sample-{n * 137}-purpose-{n % 3}", fill="black")
    draw.rectangle((50, 540, 115, 605), fill="black")
    return image


def transformed(image, rotation):
    image = image.resize((880, 1300))
    draw = ImageDraw.Draw(image)
    draw.ellipse((480, 850, 750, 1120), outline=(190, 20, 25), width=14)
    draw.line((510, 1030, 720, 940), fill=(190, 20, 25), width=9)
    image = ImageOps.expand(image, border=(18, 25, 12, 20), fill="white")
    return image.rotate(rotation, expand=True)


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_real_pdf_rotation_resize_and_different_stamp_remain_review_candidates(tmp_path, rotation):
    from bid_audit.core import Context
    from bid_audit.pdf_rules import m06

    image = certificate()
    image.save(tmp_path / "a.pdf")
    transformed(image, rotation).save(tmp_path / "b.pdf")
    docs = [{"id": x, "path": x + ".pdf", "role": "bid", "bidder": x.upper(), "round": "1", "lot": "1"} for x in ["a", "b"]]
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"schema_version": "1.0", "project_id": "synthetic", "documents": docs}))
    ctx = Context(manifest, tmp_path / "cache", permitted_root=tmp_path)
    result = m06(ctx)
    found = [r for r in result["findings"] if r["kind"] == "rotation_normalized_image_candidate"]
    assert found, "Different orientation/scan size/stamp must not erase image recall"
    assert {e["document_id"] for e in found[0]["evidence"]} == {"a", "b"}
    assert found[0]["visual_confirmation_required"] is True
    assert found[0]["risk_verdict"] is None
    assert "pixel_sha256" not in found[0], "Approximate recall is not exact pixel identity"


def context(tmp_path, source_a, source_b, *, other_lot=False):
    docs = [{"id": n, "role": "bid", "bidder": n.upper(), "round": "1", "lot": "2" if other_lot and n == "b" else "1", "_path": tmp_path / (n + ".pdf")} for n in ["a", "b"]]
    sources = {"a": source_a, "b": source_b}
    return SimpleNamespace(
        documents=lambda *roles: [d for d in docs if d["role"] in roles],
        pages=lambda d: [{"page": 7 if d["id"] == "a" else 11, "text": sources[d["id"]]}],
        evidence=lambda d, p, quote="", **kw: {"document_id": d["id"], "page": p, "quote": quote, **kw},
        derived_sources={},
        params={},
        warnings=[],
    )


def records():
    return [{"width": 500, "height": 800, "pixel_sha256": n, "grayscale_stddev": 40, "evidence": {"document_id": n, "page": p, "image_name": "/Scan"}, "bidder": n.upper(), "round": "1", "lot": "1"} for n, p in [("a", 7), ("b", 11)]]


def test_label_bound_permit_number_recalls_independently_of_image_hash(tmp_path):
    from bid_audit.m06_recall import certificate_candidates

    a = "食品经营许可证\n许可证编号：XU98765432101234\n经营者：合成经营主体"
    b = "食品经营许可证\n许可证编号：U98765432101234\n经营者：合成经营主体"
    ctx = context(tmp_path, a, b)
    source = records()
    before = deepcopy(source)
    found = certificate_candidates(ctx, source)
    assert len(found) == 1
    assert found[0]["kind"] == "certificate_identifier_candidate"
    assert found[0]["identifier_match"] == "numeric_core_possible_prefix_loss"
    assert set(found[0]["raw_identifiers"]) == {"XU98765432101234", "U98765432101234"}
    assert found[0]["visual_confirmation_required"] is True
    assert found[0]["risk_verdict"] is None
    assert source == before


def test_two_different_permits_with_same_holder_or_same_layout_do_not_match(tmp_path):
    from bid_audit.m06_recall import certificate_candidates

    a = "食品经营许可证\n许可证编号：XU98765432101234\n统一社会信用代码：91111111111111111A"
    b = a.replace("98765432101234", "98765432109999")
    assert not certificate_candidates(context(tmp_path, a, b), records())


def test_shared_issuer_or_unlabelled_numbers_cannot_seed_a_certificate_match(tmp_path):
    from bid_audit.m06_recall import certificate_candidates

    text = "食品经营许可证\n发证机关统一社会信用代码：91111111111111111A\n咨询电话：12345678901234"
    assert not certificate_candidates(context(tmp_path, text, text), records())


def test_same_digits_with_conflicting_nonmissing_prefixes_are_not_same_permit(tmp_path):
    from bid_audit.m06_recall import certificate_candidates

    a = "食品经营许可证\n许可证编号：AB98765432101234"
    assert not certificate_candidates(context(tmp_path, a, a.replace("AB", "CD")), records())


def test_shared_permit_is_scoped_to_same_lot_and_round(tmp_path):
    from bid_audit.m06_recall import certificate_candidates

    a = "食品经营许可证\n许可证编号：XU98765432101234"
    assert not certificate_candidates(context(tmp_path, a, a, other_lot=True), records())


def test_other_certificate_family_is_not_the_same_document(tmp_path):
    from bid_audit.m06_recall import certificate_candidates

    a = "食品经营许可证\n许可证编号：XU98765432101234"
    b = a.replace("食品经营许可证", "食品生产许可证")
    assert not certificate_candidates(context(tmp_path, a, b), records())


def test_multiple_ocr_pages_cannot_be_assigned_an_invented_single_page(tmp_path):
    from bid_audit.m06_recall import certificate_candidates

    a = "食品经营许可证\n许可证编号：XU98765432101234"
    ctx = context(tmp_path, "", a)
    ctx.derived_sources = {"a": {"chunks": [{"id": "chunk-a", "content": a, "positions": [[7, 0, 1, 2, 3], [8, 0, 1, 2, 3]]}]}}
    assert not certificate_candidates(ctx, records())


def test_unrelated_images_do_not_become_normalized_matches(tmp_path):
    from bid_audit.core import Context
    from bid_audit.pdf_rules import m06

    certificate().save(tmp_path / "a.pdf")
    image = Image.new("RGB", (440, 650), "white")
    draw = ImageDraw.Draw(image)
    for y in range(0, 650, 20):
        draw.rectangle((20, y, 200 + y % 170, y + 10), fill="black")
    image.save(tmp_path / "b.pdf")
    docs = [{"id": x, "path": x + ".pdf", "role": "bid", "bidder": x.upper(), "round": "1", "lot": "1"} for x in ["a", "b"]]
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps({"schema_version": "1.0", "project_id": "synthetic", "documents": docs}))
    result = m06(Context(p, tmp_path / "cache", permitted_root=tmp_path))
    assert not result["findings"]


def test_identifier_normalization_preserves_literal_spelling_and_source_quotes(tmp_path):
    from bid_audit.m06_recall import certificate_candidates

    literal = "ｘｕ９８７６５４３２１０１２３４"
    a = "食品经营许可证\n许可证编号：" + literal
    b = "食品经营许可证\n许可证编号：XU98765432101234"
    found = certificate_candidates(context(tmp_path, a, b), records())
    assert len(found) == 1
    assert found[0]["identifier_match"] == "exact_labelled_identifier"
    assert found[0]["raw_identifiers"][0] == literal
    assert found[0]["identifier_sources"][0]["source_quote"] == a


def test_m06_fact_navigation_retains_identity_and_whole_page_endpoints():
    from app.experiments.collusion_audit.fact_index import build_fact_index

    packet = {
        "summary": {"rule_id": "M06", "run_id": "M06_synthetic"},
        "sources": [{"id": "a", "path": "a.pdf", "role": "bid"}, {"id": "b", "path": "b.pdf", "role": "bid"}],
        "collections": {
            "findings": [
                {
                    "kind": "certificate_identifier_candidate",
                    "identifier_match": "numeric_core_possible_prefix_loss",
                    "certificate_family": "食品经营许可证",
                    "raw_identifiers": ["XU98765432101234", "U98765432101234"],
                    "visual_confirmation_required": True,
                    "evidence_refs": ["E1", "E2"],
                }
            ],
            "evidence": [{"evidence_id": "E1", "document_id": "a", "page": 7, "image_name": ""}, {"evidence_id": "E2", "document_id": "b", "page": 11, "image_name": ""}],
        },
    }
    from app.experiments.collusion_audit.full_results import ENCODING, _groups

    packet["encoding"] = ENCODING
    packet["complete"] = True
    packet["summary"]["collections"] = {name: {"count": len(rows)} for name, rows in packet["collections"].items()}
    packet["collections"] = {name: {"record_count": len(rows), "groups": _groups(rows)} for name, rows in packet["collections"].items()}
    row = build_fact_index(packet)["findings"][0]
    assert row["raw_identifiers"] == ["XU98765432101234", "U98765432101234"]
    assert row["identifier_match"] == "numeric_core_possible_prefix_loss"
    assert row["visual_confirmation_required"] is True
    assert [p["image_name"] for p in row["pair"]] == ["", ""]
    assert [p["page"] for p in row["pair"]] == [7, 11]


def test_missing_permit_ocr_uses_two_labelled_holder_fields_only_for_review(tmp_path):
    from bid_audit.m06_recall import certificate_candidates

    base = "食品经营许可证\n统一社会信用代码：91111111111111111A\n法定代表人（负责人）：合成人员\n"
    a = base + "许可证编号：XU98765432101234"
    found = certificate_candidates(context(tmp_path, a, base), records())
    assert len(found) == 1
    assert found[0]["kind"] == "certificate_holder_review_candidate"
    assert found[0]["identifier_match"] == "shared_labelled_holder_fields_permit_number_missing"
    assert found[0]["risk_verdict"] is None
    assert found[0]["visual_confirmation_required"] is True
    assert found[0]["raw_identifiers"] == ["XU98765432101234", ""]
    assert found[0]["holder_credit_code"] == "91111111111111111A"
    assert found[0]["holder_representative"] == "合成人员"


@pytest.mark.parametrize("change", ["different_code", "different_person", "different_permit", "issuer_code"])
def test_holder_fallback_does_not_override_conflicts_or_issuer_identity(tmp_path, change):
    from bid_audit.m06_recall import certificate_candidates

    base = "食品经营许可证\n统一社会信用代码：91111111111111111A\n法定代表人（负责人）：合成人员\n"
    a = base + "许可证编号：XU98765432101234"
    b = base
    if change == "different_code":
        b = b.replace("91111111111111111A", "92222222222222222B")
    elif change == "different_person":
        b = b.replace("合成人员", "另一人员")
    elif change == "different_permit":
        b += "许可证编号：XU98765432109999"
    else:
        a = a.replace("统一社会信用代码", "发证机关统一社会信用代码")
        b = b.replace("统一社会信用代码", "发证机关统一社会信用代码")
    assert not certificate_candidates(context(tmp_path, a, b), records())
