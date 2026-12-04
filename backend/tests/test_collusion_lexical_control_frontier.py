import copy
import json
from types import SimpleNamespace

from test_collusion_audit import scoped_profile as scoped_profile

from app.experiments.collusion_audit.fact_context import CurrentCodeFactsMiddleware, bounded_control_facts


def source():
    observations = [
        {
            "observed_form": "待核词" + str(i),
            "comparison_forms": ["对照词" + str(i)],
            "excerpt_a": "双方原始标点与正文甲" + str(i),
            "excerpt_b": "双方原始标点与正文乙" + str(i),
            "source_locations": [{"document_id": "甲", "physical_pages": [i + 1]}],
            "hypothesis_offsets": [i],
            "risk_verdict": None,
        }
        for i in range(40)
    ]
    return {"audit_run_id": "run", "rule_id": "M07", "findings": [], "general_quality_review": {"common_lexical_review": {"total_hypotheses": 600, "shown_forms": 40, "observations": observations}}}


def test_frontier_preserves_every_selected_form_and_its_literal_evidence():
    raw = source()
    before = copy.deepcopy(raw)
    legacy = bounded_control_facts(raw)
    out = bounded_control_facts(raw, preserve_lexical_frontier=True)
    assert len(legacy["general_quality_review"]["common_lexical_review"]["observations"]) == 2
    panel = out["general_quality_review"]["common_lexical_review"]
    assert panel["observations"] == raw["general_quality_review"]["common_lexical_review"]["observations"]
    assert panel["actual_shown_forms"] == 40 and panel["control_view_forms_not_sampled"]
    assert panel["total_hypotheses"] == 600 and raw == before
    assert all(row["risk_verdict"] is None for row in panel["observations"])


def test_actual_control_request_retains_later_selected_forms():
    class Request(SimpleNamespace):
        def override(self, **kw):
            return Request(**{**self.__dict__, **kw})

    adapter = SimpleNamespace(fact_indexes={"run": source()}, general_quality=False)
    out = CurrentCodeFactsMiddleware(adapter, reuse_tool_facts=True, compact_control_navigation=True, preserve_lexical_frontier=True).project(Request(messages=[]))
    text = json.dumps([m.content for m in out.messages], ensure_ascii=False)
    assert "待核词17" in text and "双方原始标点与正文乙39" in text


def test_only_explicit_local_general_quality_enables_complete_control_frontier(scoped_profile):
    p = scoped_profile
    for local, quality in [(False, False), (False, True), (True, False), (True, True)]:
        p.local_context_compat = local
        p.general_quality = quality
        p.quality_controls = True
        middleware = p.extensions().central_middlewares[0]
        assert middleware.preserve_lexical_frontier == (local and quality)
