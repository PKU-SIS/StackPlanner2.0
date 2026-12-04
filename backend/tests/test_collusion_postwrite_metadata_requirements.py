"""Required metadata is requested before generation, never repaired after it."""

import json

from test_collusion_postwrite_projection_v35 import request, setup_projection, written_messages

from app.experiments.collusion_audit.postwrite import PostWriteProtocolProjection

FIELDS = {"visual_reviewed_candidates": "只填实际双端看图且已形成判断的候选编号，不把展示当判读", "ocr_reviewed_candidates": "只填实际双端文字核对且已形成判断的候选编号", "candidate_page_count": "代码候选双端物理页去重总数，不是已看图页数"}


def test_default_protocol_inputs_remain_without_new_requirements(tmp_path):
    projection, _, _, virtual, _, _ = setup_projection(tmp_path)
    out = projection.project(request(written_messages(virtual)))
    facts = next(json.loads(m.content) for m in out.messages if getattr(m, "name", None) == "audit_postwrite_receipt")
    assert "required_metadata_fields" not in facts


def test_explicit_fields_are_requested_with_descriptions_not_host_filled_values(tmp_path):
    _, body, local, virtual, _, _ = setup_projection(tmp_path)
    p = PostWriteProtocolProjection("current", local.parent, virtual, "原始证据类别", required_metadata_fields=FIELDS)
    source = request(written_messages(virtual))
    out = p.project(source)
    facts = next(json.loads(m.content) for m in out.messages if getattr(m, "name", None) == "audit_postwrite_receipt")
    assert facts["required_metadata_fields"] == FIELDS
    assert all(isinstance(v, str) for v in facts["required_metadata_fields"].values())
    text = "\n".join(m.content for m in out.messages)
    assert "artifact_metadata" in text and "required_metadata_fields" in text and "不能将展示或召回自动视为语义判读" in text
    assert body in text and local.read_text() == body
    assert "visual_reviewed_candidates" not in source.messages[-1].content
    assert not hasattr(p, "repair_json")


def test_field_configuration_is_copied_and_no_fake_write_is_created(tmp_path):
    _, _, local, virtual, _, _ = setup_projection(tmp_path)
    fields = dict(FIELDS)
    p = PostWriteProtocolProjection("current", local.parent, virtual, "grade", required_metadata_fields=fields)
    fields.clear()
    assert p.required_metadata_fields == FIELDS
    source = request(written_messages(virtual)[:2])
    assert p.project(source) is source
