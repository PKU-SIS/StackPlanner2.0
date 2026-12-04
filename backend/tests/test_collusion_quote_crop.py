import pytest
from test_collusion_audit_vision import adapter

from app.experiments.collusion_audit.vision import render_original


def test_quote_hint_locates_real_pdf_glyphs_and_preserves_page_context(tmp_path, monkeypatch):
    tools = adapter(tmp_path, monkeypatch)
    tools.general_quality = True
    meta, encoded = render_original(tools, "d001", 1, "", quote_hint="ORIGINAL 5827")
    assert encoded and meta["quote_locator"]["status"] == "unique_text_match"
    assert meta["quote_locator"]["glyphs_independently_verified"] is False
    assert meta["physical_page"] == 1 and meta["render_scale"] == 3.0
    assert 0 <= meta["region"][1] < meta["region"][3] <= 1
    assert meta["region"][3] - meta["region"][1] < 0.5


def test_no_text_match_falls_back_to_full_original_not_absence_verdict(tmp_path, monkeypatch):
    tools = adapter(tmp_path, monkeypatch)
    tools.general_quality = True
    meta, encoded = render_original(tools, "d001", 1, "", quote_hint="MISSING")
    assert encoded and meta["quote_locator"]["status"] == "no_text_match_full_page"
    assert "region" not in meta and meta["mode"] == "original_physical_page_render"


def test_quote_hint_is_opt_in_and_does_not_coerce_invalid_array_json(tmp_path, monkeypatch):
    tools = adapter(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="general_quality"):
        render_original(tools, "d001", 1, "", quote_hint="ORIGINAL")
    tools.general_quality = True
    with pytest.raises(ValueError):
        render_original(tools, "d001", 1, "", region="[0,0,1,1]")
    with pytest.raises(ValueError):
        render_original(tools, "d001", 1, "", quote_hint="ORIGINAL", region=[0, 0, 1, 1])
