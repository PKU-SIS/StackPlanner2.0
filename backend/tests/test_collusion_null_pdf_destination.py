"""An unresolved PDF bookmark is a disclosed gap, not a lost M12 audit."""

from pathlib import Path

import pypdf
import pytest
from bid_audit.source_quality import pdf_destinations


@pytest.mark.parametrize("unknown", [None, -1, False])
def test_missing_page_target_keeps_name_and_other_valid_destinations(monkeypatch, unknown):
    class Reader:
        named_destinations = {"known": "known", "unknown": "unknown", "later": "later"}

        def __init__(self, path):
            pass

        def get_destination_page_number(self, d):
            return {"known": 0, "unknown": unknown, "later": 3}[d]

    monkeypatch.setattr(pypdf, "PdfReader", Reader)
    rows = pdf_destinations({"id": "synthetic", "_path": Path("test.pdf")})
    assert len(rows) == 3
    assert rows[0]["physical_page"] == 1 and rows[2]["physical_page"] == 4
    assert rows[1]["name"] == "unknown" and rows[1]["physical_page"] is None
    assert rows[1]["target_resolution"] == "unresolved"
    assert all("risk_verdict" not in r for r in rows)


def test_one_unresolvable_destination_does_not_drop_later_names(monkeypatch):
    class Reader:
        named_destinations = {"unresolved": "bad", "valid": "ok"}

        def __init__(self, path):
            pass

        def get_destination_page_number(self, d):
            if d == "bad":
                raise ValueError("destination outside current pages")
            return 0

    monkeypatch.setattr(pypdf, "PdfReader", Reader)
    rows = pdf_destinations({"id": "synthetic", "_path": Path("test.pdf")})
    assert rows[0]["physical_page"] is None and rows[0]["resolution_error"]["type"] == "ValueError"
    assert rows[1]["physical_page"] == 1
