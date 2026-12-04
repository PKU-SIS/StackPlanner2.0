import copy
import json
from types import SimpleNamespace

from langchain_core.messages import ToolMessage

from app.experiments.collusion_audit.closing import BudgetClosingMiddleware
from app.experiments.collusion_audit.fact_context import reuse_observed_tool_facts


def test_only_identical_current_run_tool_fields_are_referenced():
    facts = {"audit_run_id": "r", "rule_id": "M01", "records": [{"quote": "我方；。。\n证据", "page": 7}], "code_status": "partial"}
    raw = copy.deepcopy(facts)
    message = ToolMessage(json.dumps({"run_id": "r", "code_facts": facts}, ensure_ascii=False), tool_call_id="call-a", name="audit_m01")
    result = reuse_observed_tool_facts(facts, [message])
    assert facts == raw and json.loads(message.content)["code_facts"] == raw
    assert result["audit_run_id"] == "r" and result["rule_id"] == "M01"
    assert "records" not in result
    assert result["same_current_prompt_tool_fields"]["records"] == {"tool_call_id": "call-a", "json_path": "code_facts.records"}
    changed = {**facts, "records": [{"quote": "新增证据"}]}
    assert reuse_observed_tool_facts(changed, [message])["records"] == changed["records"]


def test_invalid_or_other_run_tool_results_are_never_used():
    facts = {"audit_run_id": "r", "rule_id": "M01", "records": [1]}
    messages = [ToolMessage("{bad", tool_call_id="bad", name="audit_m01"), ToolMessage(json.dumps({"code_facts": {**facts, "audit_run_id": "other"}}), tool_call_id="other", name="audit_m01")]
    assert reuse_observed_tool_facts(facts, messages) == facts


class Request:
    def __init__(self, message):
        self.messages = [message]
        self.state = {"messages": self.messages}

    def override(self, **kw):
        return SimpleNamespace(**kw)


def test_optional_context_reserve_preserves_all_raw_tool_text_and_native_choice():
    message = ToolMessage("完整证据" * 40000, tool_call_id="call", name="audit_m01")
    request = Request(message)
    old = BudgetClosingMiddleware(compact_results=True, enforce_read_limits=False)
    assert old.project(request) is request
    local = BudgetClosingMiddleware(compact_results=True, enforce_read_limits=False, context_reserve_chars=150000)
    result = local.project(request)
    assert result.tools == [] and result.messages[0] is message
    assert "partial" in result.messages[-1].content and "Central" in result.messages[-1].content
    assert "reporter" not in result.messages[-1].content.lower()
    small = Request(ToolMessage("short", tool_call_id="small", name="audit_m01"))
    assert local.project(small) is small


def test_local_central_payload_uses_actual_vllm_thinking_protocol():
    from app.experiments.collusion_audit.central_decision import verify_central_settings
    from deerflow.config import get_app_config
    from deerflow.config.model_config import ModelConfig

    cfg = get_app_config().model_copy(deep=True)
    cfg.models = [
        ModelConfig(
            name="qwen3-8-27b",
            model="qwen3.8-27b",
            use="deerflow.models.vllm_provider:VllmChatModel",
            api_key="EMPTY",
            base_url="http://127.0.0.1:8075/v1",
            max_retries=0,
            supports_thinking=True,
            supports_reasoning_effort=False,
            when_thinking_enabled={"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}},
            when_thinking_disabled={"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}},
        )
    ]
    cfg = type(cfg).model_validate(cfg.model_dump())
    verified = verify_central_settings(cfg)
    assert verified["thinking"] is True and verified["reasoning_effort"] is None
    assert verified["http_read_seconds"] == 510 and verified["sdk_retries"] == 0


def test_repeated_source_transport_is_exact_and_handles_marker_collisions():
    from app.experiments.collusion_audit.fact_context import expand_repeated_source_text, pack_repeated_source_text

    quote = '原文含错误；。），以及\n完整换行与"引号"。' * 80
    raw = {"evidence": [{"quote": quote, "page": 4}, {"quote": quote, "page": 8}], "n": 0.5, "flags": [False, None]}
    packed = pack_repeated_source_text(raw)
    assert expand_repeated_source_text(packed) == raw
    assert len(json.dumps(packed, ensure_ascii=False)) < len(json.dumps(raw, ensure_ascii=False))
    assert packed["evidence"][0]["page"] == 4 and packed["evidence"][1]["page"] == 8
    assert raw["evidence"][0]["quote"] == quote
    collision = {"raw": {"_source_text_ref": "T0"}, **raw}
    assert pack_repeated_source_text(collision) == collision


def test_local_read_windows_preserve_every_character_and_keep_cloud_default():
    from app.experiments.collusion_audit.tools import AuditTools

    text = "双端证据；。），中文与Unicode🟦\n" * 50000
    cloud = SimpleNamespace(resilient_delivery=True, local_context_compat=False)
    local = SimpleNamespace(resilient_delivery=True, local_context_compat=True)
    old_size = AuditTools.read_window_length(cloud, text, 0, 512000)
    new_size = AuditTools.read_window_length(local, text, 0, 512000)
    assert new_size < old_size
    assert len(text[:new_size].encode("utf-8")) <= 180000
    parts = []
    offset = 0
    while offset < len(text):
        size = AuditTools.read_window_length(local, text, offset, 512000)
        assert size > 0
        parts.append(text[offset : offset + size])
        offset += size
    assert "".join(parts) == text


def test_context_text_reserve_does_not_count_image_bytes_as_text_tokens():
    image = ToolMessage(content=[{"type": "text", "text": "原图"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "a" * 300000}}], tool_call_id="image", name="view_image_pair")
    request = Request(image)
    guard = BudgetClosingMiddleware(enforce_read_limits=False, context_reserve_chars=150000)
    assert guard.project(request) is request
