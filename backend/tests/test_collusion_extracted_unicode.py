"""Source extraction Unicode handling, independent of model output JSON."""

import json
from types import SimpleNamespace

import pytest
from bid_audit import core


def context(tmp_path, monkeypatch, text):
    root = tmp_path / "project"
    root.mkdir()
    pdf = root / "source.pdf"
    pdf.write_bytes(b"%PDF-original-source-unchanged")
    manifest = {"schema_version": "1.0", "project_id": "generic", "data_root": ".", "documents": [{"id": "d001", "path": "source.pdf", "role": "tender"}]}
    (root / "manifest.json").write_text(json.dumps(manifest))
    calls = []

    def reader(path):
        calls.append(path)
        return SimpleNamespace(is_encrypted=False, pages=[SimpleNamespace(extract_text=lambda: text)])

    monkeypatch.setattr(core, "PdfReader", reader)
    return core.Context(root / "manifest.json", tmp_path / "cache", permitted_root=root), calls, pdf


def test_pdf_utf16_pairs_and_isolated_units_have_lossless_provenance(tmp_path, monkeypatch):
    raw = "中文" + "\ud835\udc68" + "甲" + "\ud835" + "乙" + "\udc68" + "普通正文" * 12
    ctx, _, pdf = context(tmp_path, monkeypatch, raw)
    before = pdf.read_bytes()
    page = ctx.pages(ctx.docs[0])[0]
    assert page["text"] == "中文𝑨甲�乙�" + "普通正文" * 12
    notice = page["text_unicode_notice"]
    assert notice["paired_sequences_decoded"] == 1
    assert notice["unpaired_code_units"] == [{"offset": 5, "code_unit": "U+D835"}, {"offset": 7, "code_unit": "U+DC68"}]
    # Exact original Python code units remain inspectable, not silently dropped.
    assert notice["original_text_code_points"] == [ord(c) for c in raw]
    assert any("unpaired UTF-16" in x and "original image" in x for x in ctx.warnings)
    assert pdf.read_bytes() == before
    assert "\ud835" not in page["text"] and "\udc68" not in page["text"]
    json.dumps(page, ensure_ascii=False).encode("utf-8")


def test_unicode_source_notice_and_warning_survive_cache_reuse(tmp_path, monkeypatch):
    raw = "证据正文" * 20 + "\ud835"
    ctx, calls, _ = context(tmp_path, monkeypatch, raw)
    first = ctx.pages(ctx.docs[0])
    other = core.Context(ctx.manifest_path, ctx.cache, permitted_root=ctx.root)
    assert other.pages(other.docs[0]) == first
    assert len(calls) == 1
    assert any("unpaired UTF-16" in x for x in other.warnings)
    assert len(list(ctx.cache.glob("*.json"))) == 1


@pytest.mark.parametrize("text", ["中文（标点）；，。" * 12, "𝑨𠮷😀" * 20, "普通正文" * 20])
def test_scalar_unicode_extraction_is_unchanged(tmp_path, monkeypatch, text):
    ctx, _, _ = context(tmp_path, monkeypatch, text)
    page = ctx.pages(ctx.docs[0])[0]
    assert page == {"page": 1, "text": text}
    assert not any("UTF-16" in x for x in ctx.warnings)
