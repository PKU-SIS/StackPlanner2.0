from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image


@pytest.fixture(autouse=True)
def vendor(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor/bid_audit_tools"))


def image_run(monkeypatch, tmp_path, color):
    from bid_audit import pdf_rules

    calls = []

    class Obj(dict):
        indirect_reference = SimpleNamespace(idnum=9, generation=0)

        def get_object(self):
            return self

    imageobj = Obj({"/Subtype": "/Image", "/ColorSpace": color})

    class Images:
        def keys(self):
            return ["/I"]

        def __getitem__(self, k):
            calls.append(k)
            return SimpleNamespace(image=Image.new("RGB", (64, 64), (len(calls) * 50, 0, 0)), data=b"encoded")

    class Page(dict):
        images = Images()

    pages = [Page({"/Resources": {"/XObject": {"/I": imageobj}}}) for _ in range(2)]
    monkeypatch.setattr(pdf_rules, "PdfReader", lambda _: SimpleNamespace(pages=pages))
    ctx = SimpleNamespace(cache=tmp_path, warnings=[], evidence=lambda d, p, quote="", **kw: {"document_id": d["id"], "page": p, **kw})
    doc = {"id": "a", "_path": tmp_path / "a.pdf", "sha256": "hash", "round": "1", "lot": "1", "bidder": "A"}
    return pdf_rules.image_records(ctx, doc), calls


def test_repeated_same_image_object_is_decoded_once_but_both_pages_retained(monkeypatch, tmp_path):
    rows, calls = image_run(monkeypatch, tmp_path, "/DeviceRGB")
    assert len(calls) == 1
    assert [r["evidence"]["page"] for r in rows] == [1, 2]
    assert rows[0]["pixel_sha256"] == rows[1]["pixel_sha256"]


def test_named_page_dependent_color_space_is_not_shared(monkeypatch, tmp_path):
    rows, calls = image_run(monkeypatch, tmp_path, "/PageColor")
    assert len(calls) == 2
    assert rows[0]["pixel_sha256"] != rows[1]["pixel_sha256"]
