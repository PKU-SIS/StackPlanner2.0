"""M11 must preserve original font matches while exposing real PDF object facts."""

import hashlib
import json

from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)

from bid_audit.core import Context
from bid_audit.pdf_rules import m11


def pdf(path, program=b"font", field="/FontFile2", prefix="ABCDEF+", metadata=True):
    writer = PdfWriter()
    writer.metadata = None
    if metadata:
        writer.add_metadata(
            {
                "/Creator": "Writer",
                "/Producer": "Export",
                "/CreationDate": "D:20250301120000",
                "/ModDate": "D:20250301140000",
            }
        )
    stream = DecodedStreamObject()
    stream.set_data(program)
    font_name = NameObject("/" + prefix + "Demo")
    desc = DictionaryObject(
        {
            NameObject("/FontName"): font_name,
            NameObject("/Flags"): NumberObject(4),
            NameObject(field): writer._add_object(stream.flate_encode()),
        }
    )
    font = DictionaryObject(
        {
            NameObject("/BaseFont"): font_name,
            NameObject("/FontDescriptor"): writer._add_object(desc),
        }
    )
    fonts = DictionaryObject({NameObject("/F1"): writer._add_object(font)})
    for _ in range(2):
        page = writer.add_blank_page(width=100, height=100)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
    writer.write(path)


def audit(root, rows):
    manifest = root / "manifest.json"
    manifest.write_text(
        json.dumps(
            dict(
                schema_version="1.0",
                project_id="test",
                documents=[
                    dict(id=name, path=name + ".pdf", role="bid", bidder=name, lot=lot)
                    for name, lot in rows
                ],
            )
        )
    )
    return m11(Context(manifest, root / "cache"))


def test_decoded_bytes_descriptor_pdf_metadata_cache_and_scope(tmp_path):
    pdf(tmp_path / "a.pdf")
    pdf(tmp_path / "b.pdf", field="/FontFile3", prefix="", metadata=False)
    pdf(tmp_path / "c.pdf")
    rows = [("a", "1"), ("b", "1"), ("c", "2")]
    data = audit(tmp_path, rows)
    assert data == audit(tmp_path, rows)
    assert data["metrics"]["embedded_font_occurrences"] == 6
    shared = [
        x for x in data["findings"] if x["kind"] == "identical_embedded_font_bytes"
    ]
    assert len(shared) == 1 and len(shared[0]["evidence"]) == 4
    details = data["shared_font_details"]
    assert data["metrics"]["shared_font_summary"]["preview"] == details
    assert [x["document_id"] for x in details] == ["a", "b"]
    a, b = details
    assert a["sha256"] == shared[0]["sha256"] == hashlib.sha256(b"font").hexdigest()
    assert (
        a["decoded_bytes"] == 4
        and a["occurrences"] == 2
        and a["representative_page"] == 1
    )
    assert a["stream_key"] == "/FontFile2" and b["stream_key"] == "/FontFile3"
    assert (
        a["descriptor"]["FontName"] == "/ABCDEF+Demo" and a["descriptor"]["Flags"] == 4
    )
    assert a["subset_prefix"] == "ABCDEF" and b["subset_prefix"] is None
    assert a["pdf_info"] == dict(
        Creator="Writer",
        Producer="Export",
        CreationDate="D:20250301120000",
        ModDate="D:20250301140000",
    )
    assert all(value is None for value in b["pdf_info"].values())
    assert a["embedding_extent"] == b["embedding_extent"] == "unknown"


def test_same_name_distinct_programs_are_not_byte_matches(tmp_path):
    pdf(tmp_path / "a.pdf")
    pdf(tmp_path / "b.pdf", program=b"other")
    data = audit(tmp_path, [("a", "1"), ("b", "1")])
    assert not data["shared_font_details"]
    assert data["findings"] and all(
        x["kind"] == "shared_font_name_or_prefix" for x in data["findings"]
    )


def test_preview_is_bounded_and_every_file_remains_accessible(tmp_path):
    rows = [(str(i), "1") for i in range(22)]
    for name, _ in rows:
        pdf(tmp_path / (name + ".pdf"), field="/FontFile")
    data = audit(tmp_path, rows)
    summary = data["metrics"]["shared_font_summary"]
    assert len(summary["preview"]) <= 20
    assert summary["total"] == len(data["shared_font_details"]) == 22
    assert summary["truncated"]


def test_font_coverage_counts_compared_files_bidders_and_physical_pages(tmp_path):
    from bid_audit.enhanced_rules import run

    docs = []
    for i, bidder in enumerate(["a", "a", "b", None]):
        pdf(tmp_path / f"{i}.pdf")
        docs.append(
            dict(
                id=str(i),
                path=f"{i}.pdf",
                role="bid" if bidder else "tender",
                bidder=bidder,
            )
        )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(dict(schema_version="1.0", project_id="test", documents=docs))
    )
    totals = run(Context(manifest, tmp_path / "cache"), "M11")["metrics"][
        "font_scan_totals"
    ]
    assert totals["bidder_count"] == 2
    assert totals["bid_pdf_count"] == 3
    assert totals["physical_page_count"] == 6
    assert totals["pages_with_font_resources"] == 6
