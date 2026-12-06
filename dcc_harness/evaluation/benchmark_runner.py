"""Run one benchmark task through the unmodified native StackPlanner graph."""

from __future__ import annotations

import asyncio
import copy as _clasp_copy
import dataclasses
import hashlib
import json
import math
import os
import threading
import time
from contextvars import ContextVar as _ClaspContextVar
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from deerflow.models.vllm_provider import VllmChatModel
from langchain_openai import ChatOpenAI

from dcc_harness.datasets.benchmark_plugins import (
    build_inputs,
    configure_dataset_app,
    resolve_dataset_plugin,
)
from dcc_harness.datasets.benchmarks import Task
from dcc_harness.model_transport import _loop_local_async_client

from .benchmarks import (
    PROTOCOL,
    DeliveryError,
    extract_delivery,
    native_model_error_status,
)

_CLASP_ACTIVE_ROLLOUT: dict[str, Any] | None = None
_CLASP_RECORD_LOCK = threading.Lock()
_CLASP_CALL_SEQ = 0
_CLASP_SESSION_SEQ: dict[str, int] = {}
_CLASP_IN_CALL: _ClaspContextVar[bool] = _ClaspContextVar("clasp_in_call", default=False)
_CLASP_LAST_WIRE_REQ: _ClaspContextVar[dict[str, Any] | None] = _ClaspContextVar("clasp_last_wire_req", default=None)


def _interface_recording_enabled() -> bool:
    return os.environ.get("SP_RECORD_INTERFACE_CALLS") == "1" or os.environ.get("CLASP_RECORD_INTERFACE_CALLS") == "1"


def _clasp_resolve_session_and_role(model_self: Any, wire_req: dict[str, Any], run_id: str) -> tuple[str, str, str | None]:
    msgs = wire_req.get("messages") or []
    tools = wire_req.get("tools") or []
    sys_texts = [str(m.get("content") or "") for m in msgs if isinstance(m, dict) and m.get("role") == "system"]
    joined_sys = "\n".join(sys_texts)
    if not tools and ("Summarize" in joined_sys or "summary of the conversation" in joined_sys.lower()):
        return f"{run_id}::helper::summarizer", "helper_summarizer", None

    action_id = None
    parsed_sub_role = None
    tag = "<sp-subagent-task>"
    for m in reversed(msgs):
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        body = m.get("content")
        if isinstance(body, str) and tag in body:
            rest = body.split(tag, 1)[1].lstrip()
            try:
                obj, _ = json.JSONDecoder().raw_decode(rest)
                if isinstance(obj, dict):
                    action_id = str(obj.get("action_id") or "") or None
                    st = str(obj.get("subagent_type") or "")
                    if st:
                        parsed_sub_role = st if st.startswith("sp-") else f"sp-{st}"
                    break
            except (ValueError, TypeError):
                continue

    meta = getattr(model_self, "_clasp_session_meta", None)
    if isinstance(meta, dict) and meta.get("role"):
        role = str(meta["role"])
        sid = f"{run_id}::sub::{action_id}" if action_id else str(meta["session_id"])
        return sid, role, action_id
    if parsed_sub_role:
        sid = f"{run_id}::sub::{action_id or 'unknown'}"
        return sid, parsed_sub_role, action_id

    tool_names = [str((t.get("function") or {}).get("name") or "") for t in tools if isinstance(t, dict)]
    if (
        any(n.startswith("sp_") for n in tool_names)
        or "StackPlanner" in joined_sys
        or "<sp-task-context>" in joined_sys
        or any("<sp-text-delivery-protocol>" in str(m.get("content") or "") for m in msgs if isinstance(m, dict))
    ):
        return f"{run_id}::central", "central", None
    return f"{run_id}::helper::other", "helper_other", None


def _clasp_emit_call_record(model_self: Any, wire_req: dict[str, Any] | None, message: Any, finish_reason: str | None = None) -> None:
    global _CLASP_CALL_SEQ
    if not _interface_recording_enabled():
        return
    active = _CLASP_ACTIVE_ROLLOUT
    if not active or not isinstance(wire_req, dict) or message is None:
        return
    if getattr(message, "invalid_tool_calls", None):
        return
    add_kw = getattr(message, "additional_kwargs", None) or {}
    if isinstance(add_kw, dict) and (add_kw.get("error_type") or add_kw.get("refusal")):
        return

    raw_content = getattr(message, "content", "")
    if isinstance(raw_content, list):
        parts = [
            p if isinstance(p, str) else str(p.get("text", ""))
            for p in raw_content
            if isinstance(p, str) or (isinstance(p, dict) and p.get("type") == "text")
        ]
        content = "\n".join(parts)
    else:
        content = str(raw_content or "")

    tcalls_out = []
    for idx, tc in enumerate(getattr(message, "tool_calls", None) or []):
        if not isinstance(tc, dict):
            continue
        tcalls_out.append(
            {
                "id": str(tc.get("id") or f"call_{idx}"),
                "type": "function",
                "function": {
                    "name": str(tc.get("name") or ""),
                    "arguments": json.dumps(tc.get("args") or {}, ensure_ascii=False),
                },
            }
        )
    if not content.strip() and not tcalls_out:
        return

    resp_msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tcalls_out:
        resp_msg["tool_calls"] = tcalls_out

    run_id = str(active["run_id"])
    session_id, role, action_id = _clasp_resolve_session_and_role(model_self, wire_req, run_id)
    req_clean = {
        "messages": wire_req.get("messages") or [],
        "tools": wire_req.get("tools") or [],
        "tool_choice": wire_req.get("tool_choice"),
        "response_format": wire_req.get("response_format"),
    }
    with _CLASP_RECORD_LOCK:
        call_idx = _CLASP_CALL_SEQ
        _CLASP_CALL_SEQ += 1
        s_idx = _CLASP_SESSION_SEQ.get(session_id, 0)
        _CLASP_SESSION_SEQ[session_id] = s_idx + 1
        rec = {
            "task_id": active["task_id"],
            "benchmark": active["benchmark"],
            "thread_id": active["thread_id"],
            "run_id": run_id,
            "session_id": session_id,
            "action_id": action_id,
            "role": role,
            "call_index": call_idx,
            "session_call_index": s_idx,
            "model": str(wire_req.get("model") or getattr(model_self, "model_name", "") or ""),
            "finish_reason": finish_reason,
            "request": req_clean,
            "response": resp_msg,
        }
        log_path: Path = active["log_path"]
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


class _LoopLocalTransport:
    """Keep native model behavior while isolating its asynchronous pool."""

    def __init__(self, **kwargs):
        from deerflow.models.factory import _apply_stream_chunk_timeout_default

        _apply_stream_chunk_timeout_default("langchain_openai:ChatOpenAI", kwargs)
        kwargs["http_async_client"] = _loop_local_async_client(
            timeout=kwargs.get("timeout")
        )
        # Keep the default sync client proxy-aware too: LangChain's socket
        # transport otherwise shadows environment proxies beside our async client.
        kwargs.setdefault("http_socket_options", ())
        super().__init__(**kwargs)

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        base_url = str(getattr(self, "openai_api_base", "") or "")
        if "api.deepseek.com" in base_url and os.environ.get("SP_SKIP_DEEPSEEK_OFFPEAK_GUARD") != "1":
            import datetime as _dt
            from zoneinfo import ZoneInfo as _ZoneInfo

            while True:
                _now = _dt.datetime.now(_ZoneInfo("Asia/Shanghai"))
                if _now.weekday() >= 5:
                    break
                _mins = _now.hour * 60 + _now.minute + _now.second / 60.0
                if (9 * 60 - 5) <= _mins < (12 * 60 + 5):
                    time.sleep(min(30.0, max(1.0, ((12 * 60 + 5) - _mins) * 60.0)))
                    continue
                if (14 * 60 - 5) <= _mins < (18 * 60 + 5):
                    time.sleep(min(30.0, max(1.0, ((18 * 60 + 5) - _mins) * 60.0)))
                    continue
                break
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if "api.deepseek.com" not in base_url and "api.openai.com" not in base_url and isinstance(payload, dict):
            # Clamp max_tokens against configured context headroom on very large prompts
            # without ever stripping max_tokens to unbounded (which would let a single
            # subagent turn generate until context exhaustion).
            ctx_limit = int(os.environ.get("SP_VLLM_CONTEXT_WINDOW", "65536"))
            est_prompt_tokens = len(str(payload.get("messages", ""))) // 3
            token_key = "max_tokens" if isinstance(payload.get("max_tokens"), int) else ("max_completion_tokens" if isinstance(payload.get("max_completion_tokens"), int) else None)
            cur_max = payload.get(token_key) if token_key else None
            if isinstance(cur_max, int) and cur_max > 0 and est_prompt_tokens + cur_max > ctx_limit:
                remaining = ctx_limit - est_prompt_tokens - 256
                if remaining >= 512:
                    payload[token_key] = min(cur_max, remaining)
                else:
                    payload.pop("max_tokens", None)
                    payload.pop("max_completion_tokens", None)
        spec = self.request_adapter_spec
        if not spec:
            if _interface_recording_enabled() and isinstance(payload, dict):
                _CLASP_LAST_WIRE_REQ.set(_clasp_copy.deepcopy(payload))
            return payload
        from importlib import import_module

        module, separator, attribute = spec.partition(":")
        if not separator or not module or not attribute:
            raise ValueError("model request adapter must use module:attribute")
        adapter = getattr(import_module(module), attribute)
        result = adapter(payload)
        if not isinstance(result, dict):
            raise ValueError("model request adapter must return a request object")
        if _interface_recording_enabled():
            _CLASP_LAST_WIRE_REQ.set(_clasp_copy.deepcopy(result))
        return result

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if not _interface_recording_enabled() or _CLASP_IN_CALL.get():
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        tok = _CLASP_IN_CALL.set(True)
        _CLASP_LAST_WIRE_REQ.set(None)
        try:
            res = super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
            if res.generations:
                gen = res.generations[0]
                fin = (gen.generation_info or {}).get("finish_reason") or getattr(gen.message, "response_metadata", {}).get("finish_reason")
                _clasp_emit_call_record(self, _CLASP_LAST_WIRE_REQ.get(), gen.message, fin)
            return res
        finally:
            _CLASP_IN_CALL.reset(tok)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if not _interface_recording_enabled() or _CLASP_IN_CALL.get():
            return await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
        tok = _CLASP_IN_CALL.set(True)
        _CLASP_LAST_WIRE_REQ.set(None)
        try:
            res = await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
            if res.generations:
                gen = res.generations[0]
                fin = (gen.generation_info or {}).get("finish_reason") or getattr(gen.message, "response_metadata", {}).get("finish_reason")
                _clasp_emit_call_record(self, _CLASP_LAST_WIRE_REQ.get(), gen.message, fin)
            return res
        finally:
            _CLASP_IN_CALL.reset(tok)

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        if not _interface_recording_enabled() or _CLASP_IN_CALL.get():
            yield from super()._stream(messages, stop=stop, run_manager=run_manager, **kwargs)
            return
        tok = _CLASP_IN_CALL.set(True)
        _CLASP_LAST_WIRE_REQ.set(None)
        acc = None
        completed_clean = False
        try:
            for chunk in super()._stream(messages, stop=stop, run_manager=run_manager, **kwargs):
                acc = chunk if acc is None else acc + chunk
                yield chunk
            completed_clean = True
        finally:
            if completed_clean and acc is not None:
                fin = (acc.generation_info or {}).get("finish_reason")
                _clasp_emit_call_record(self, _CLASP_LAST_WIRE_REQ.get(), acc.message, fin)
            _CLASP_IN_CALL.reset(tok)

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if not _interface_recording_enabled() or _CLASP_IN_CALL.get():
            async for chunk in super()._astream(messages, stop=stop, run_manager=run_manager, **kwargs):
                yield chunk
            return
        tok = _CLASP_IN_CALL.set(True)
        _CLASP_LAST_WIRE_REQ.set(None)
        acc = None
        completed_clean = False
        try:
            async for chunk in super()._astream(messages, stop=stop, run_manager=run_manager, **kwargs):
                acc = chunk if acc is None else acc + chunk
                yield chunk
            completed_clean = True
        finally:
            if completed_clean and acc is not None:
                fin = (acc.generation_info or {}).get("finish_reason")
                _clasp_emit_call_record(self, _CLASP_LAST_WIRE_REQ.get(), acc.message, fin)
            _CLASP_IN_CALL.reset(tok)


class BenchmarkChatOpenAI(_LoopLocalTransport, ChatOpenAI):
    """OpenAI-compatible evaluation transport for native Central and helpers."""

    request_adapter_spec: str | None = None

class BenchmarkVllmChatModel(_LoopLocalTransport, VllmChatModel):
    """The same loop isolation with native Qwen/vLLM tool-call recovery."""

    request_adapter_spec: str | None = None


@dataclasses.dataclass(frozen=True)
class Settings:
    config: str
    base_url: str
    model: str
    api_key_env: str = "DCC_MODEL_API_KEY"
    max_iterations: int = 20
    max_tokens: int = 4096
    timeout: float = 900.0
    temperature: float = 0.0
    top_p: float = 1.0
    seed: int | None = None
    thinking: str | None = None
    recover_qwen_tool_calls: bool = False
    dataset_plugins: tuple[str, ...] = ()
    non_interactive: bool = True
    max_concurrent_subagents: int = 1
    central_timeout: float | None = None
    central_retry_timeout: float | None = None
    enable_post_read_verification: bool = True
    monotonic_post_read_fallback: bool = True
    max_post_read_verifications: int = 2
    skip_empty_memory_preflight: bool = True
    dedup_duplicate_query: bool = True
    subagent_max_tokens: int | None = None
    subagent_repetition_penalty: float | None = None
    researcher_model: str | None = None
    researcher_base_url: str | None = None
    researcher_api_key_env: str | None = None
    coder_model: str | None = None
    coder_base_url: str | None = None
    coder_api_key_env: str | None = None
    reporter_model: str | None = None
    reporter_base_url: str | None = None
    reporter_api_key_env: str | None = None

    def __post_init__(self) -> None:
        from deerflow.sp.agent_tools import DEFAULT_SP_ACTION_LIMIT

        if (
            isinstance(self.max_concurrent_subagents, bool)
            or not isinstance(self.max_concurrent_subagents, int)
            or not 1 <= self.max_concurrent_subagents <= 4
        ):
            raise ValueError("max_concurrent_subagents must be an integer in [1, 4]")
        for field in ("central_timeout", "central_retry_timeout"):
            value = getattr(self, field)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{field} must be positive and finite")
        if not 2 <= self.max_iterations <= DEFAULT_SP_ACTION_LIMIT:
            raise ValueError(
                f"max_actions must be in [2, {DEFAULT_SP_ACTION_LIMIT}], the native SP action range"
            )
        if (
            self.max_iterations < 1
            or self.max_tokens < 1
            or not math.isfinite(self.timeout)
            or self.timeout <= 0
        ):
            raise ValueError("execution budgets must be positive and finite")
        if not math.isfinite(self.temperature) or not 0 <= self.temperature <= 2:
            raise ValueError("temperature must be in [0, 2]")
        if not math.isfinite(self.top_p) or not 0 < self.top_p <= 1:
            raise ValueError("top_p must be in (0, 1]")


def json_value(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return json_value(value.model_dump(mode="json"))
    if dataclasses.is_dataclass(value):
        return json_value(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return type(value).__name__


def effective_app(settings: Settings, benchmark: str | None = None):
    """Resolve the same endpoint for native helpers that bypass role injection.

    In particular native context compaction constructs its own model from
    AppConfig. Credentials stay in this in-memory object, never the manifest.
    """
    from deerflow.config.app_config import AppConfig

    app = AppConfig.from_file(settings.config)
    if len(app.models) != 1:
        raise ValueError("benchmark config must select exactly one recorded model")
    values = {
        "model": settings.model,
        "base_url": settings.base_url,
        "api_key": os.environ.get(settings.api_key_env) or "EMPTY",
        "use": f"{__name__}:BenchmarkVllmChatModel"
        if settings.recover_qwen_tool_calls
        else f"{__name__}:BenchmarkChatOpenAI",
        "max_tokens": settings.max_tokens,
        "timeout": settings.timeout,
        "temperature": settings.temperature,
        "seed": settings.seed,
        "top_p": settings.top_p,
        "max_retries": 0,
        "streaming": False,
    }
    if benchmark is not None:
        plugin = resolve_dataset_plugin(benchmark, settings.dataset_plugins)
        if settings.recover_qwen_tool_calls and plugin.vllm_provider:
            values["use"] = plugin.vllm_provider
        if plugin.model_request_adapter:
            values["request_adapter_spec"] = plugin.model_request_adapter
    def _build_extra_body(target_url: str) -> dict[str, Any] | None:
        if not settings.thinking:
            return None
        eb: dict[str, Any] = {"thinking": {"type": settings.thinking}}
        if "api.deepseek.com" not in str(target_url or "") and "api.openai.com" not in str(target_url or ""):
            eb["chat_template_kwargs"] = {"enable_thinking": settings.thinking == "enabled"}
        return eb

    if settings.thinking:
        values["extra_body"] = _build_extra_body(settings.base_url)
    # Revalidate so AppConfig rebuilds its native name -> model indexes; merely
    # replacing models[0] leaves get_model_config() pointing at the template.
    payload = app.model_dump(mode="python")
    template_model = dict(payload["models"][0])
    payload["models"][0].update(values)
    role_specs = (
        ("sp-researcher", "researcher", settings.researcher_model, settings.researcher_base_url, settings.researcher_api_key_env),
        ("sp-coder", "coder", settings.coder_model, settings.coder_base_url, settings.coder_api_key_env),
        ("sp-reporter", "reporter", settings.reporter_model, settings.reporter_base_url, settings.reporter_api_key_env),
    )
    for sp_role, prefix, r_model, r_url, r_key_env in role_specs:
        if not r_model:
            continue
        role_entry_name = f"{prefix}-benchmark-model"
        role_values = dict(template_model)
        role_values.update(values)
        role_values["name"] = role_entry_name
        role_values["display_name"] = f"{prefix.title()} Benchmark API"
        role_values["model"] = r_model
        effective_r_url = r_url or settings.base_url
        if r_url:
            role_values["base_url"] = r_url
        if settings.thinking:
            role_values["extra_body"] = _build_extra_body(effective_r_url)
        if r_key_env:
            role_values["api_key"] = os.environ.get(r_key_env) or "EMPTY"
        payload["models"].append(role_values)
        payload.setdefault("subagents", {}).setdefault("agents", {}).setdefault(sp_role, {})["model"] = role_entry_name
    if settings.researcher_model:
        _auditor_entry = "researcher-benchmark-model"
        for _aux_role in ("sp-perception", "sp-outline"):
            payload.setdefault("subagents", {}).setdefault("agents", {}).setdefault(_aux_role, {})["model"] = _auditor_entry
        if not settings.reporter_model:
            payload.setdefault("subagents", {}).setdefault("agents", {}).setdefault("sp-reporter", {})["model"] = _auditor_entry
    app = AppConfig.model_validate(payload)
    if (
        app.summarization.model_name
        and app.summarization.model_name != app.models[0].name
    ):
        raise ValueError(
            "benchmark summarization must use the selected model, not an unrecorded endpoint"
        )
    if benchmark is not None:
        app = configure_dataset_app(
            app, resolve_dataset_plugin(benchmark, settings.dataset_plugins)
        )
    return app


def failure_status(state: dict) -> str:
    """Classify observed native failures without imposing execution gates."""
    for message in reversed(json_value(state.get("messages") or [])):
        if message.get("type") != "ai":
            continue
        error_type = (message.get("additional_kwargs") or {}).get("error_type")
        if error_type:
            # Native LLMErrorHandlingMiddleware serializes type(exc).__name__.
            # These exact errors follow a returned, invalid policy generation;
            # keep unknown/provider/transport errors on the infrastructure path.
            return native_model_error_status(error_type)
        if message.get("invalid_tool_calls") or (
            "DSML" in str(message.get("content", "")) and not message.get("tool_calls")
        ):
            return "protocol_error"
    return "unfinished"


async def run_task(task: Task, settings: Settings, *, output_dir: Path) -> dict:
    from deerflow.runtime.user_context import reset_current_user, set_current_user

    identity = uuid4().hex
    token = set_current_user(SimpleNamespace(id=f"bench-{identity}"))
    try:
        return await _run_task(task, settings, output_dir=output_dir, identity=identity)
    finally:
        reset_current_user(token)


async def _run_task(
    task: Task, settings: Settings, *, output_dir: Path, identity: str
) -> dict:
    from deerflow.config.app_config import set_app_config
    from deerflow.config.paths import get_paths
    from deerflow.sandbox.sandbox_provider import reset_sandbox_provider
    from deerflow.sp.runtime import make_sp_agent

    plugin = resolve_dataset_plugin(task.benchmark, settings.dataset_plugins)
    output_dir.mkdir(parents=True, exist_ok=False)
    thread_id, run_id = f"bench-{identity}", f"run-{identity}"
    context = {
        "thread_id": thread_id,
        "run_id": run_id,
        "episode_id": f"episode-{identity}",
        "user_id": f"bench-{identity}",
        "non_interactive": settings.non_interactive,
    }
    result = dict(
        task_id=task.id,
        benchmark=task.benchmark,
        split=task.split,
        protocol=PROTOCOL,
        **context,
        status="unfinished",
        detail="",
        native_returned=False,
        input_sha256=task.input_sha256(),
    )
    started = time.monotonic()
    abort = threading.Event()
    context["__run_abort_event"] = abort
    state = {}
    app = effective_app(settings, task.benchmark)
    set_app_config(app)
    # This entry point runs tasks serially. Rebuild the native provider so its
    # static public-skill mount follows the current dataset's skill root.
    reset_sandbox_provider()
    config = {
        "configurable": {
            **context,
            "model_name": app.models[0].name,
            "max_concurrent_subagents": settings.max_concurrent_subagents,
            "sp_max_actions": settings.max_iterations,
            "sp_enable_post_read_verification": settings.enable_post_read_verification,
            "sp_monotonic_post_read_fallback": settings.monotonic_post_read_fallback,
            "sp_max_post_read_verifications": settings.max_post_read_verifications,
            "sp_skip_empty_memory_preflight": settings.skip_empty_memory_preflight,
            "sp_dedup_duplicate_query": settings.dedup_duplicate_query,
        },
        "context": context,
    }
    if settings.subagent_max_tokens is not None:
        config["configurable"]["sp_subagent_max_tokens"] = settings.subagent_max_tokens
    if settings.subagent_repetition_penalty is not None:
        config["configurable"]["sp_subagent_repetition_penalty"] = settings.subagent_repetition_penalty
    for field, native_key in (
        ("central_timeout", "sp_central_timeout_seconds"),
        ("central_retry_timeout", "sp_central_retry_timeout_seconds"),
    ):
        value = getattr(settings, field)
        if value is not None:
            config["configurable"][native_key] = value
    inputs = {}
    phase = "input"

    async def execute():
        nonlocal state
        # Deliberately no executor_provider/action_executor override: the SP
        # default DR2SPExecutorProvider owns native role execution and tools.
        graph = make_sp_agent(config, app_config=app)
        with (output_dir / "trace.jsonl").open("x", encoding="utf-8") as trace:
            async for kind, payload in graph.astream(
                inputs,
                config={
                    "configurable": {"thread_id": thread_id},
                    "recursion_limit": max(512, settings.max_iterations * 32),
                },
                context=context,
                stream_mode=["values", "custom"],
            ):
                if kind == "values":
                    state = payload
                trace.write(
                    json.dumps(
                        {"kind": kind, "data": json_value(payload)}, ensure_ascii=False
                    )
                    + "\n"
                )
                trace.flush()
            os.fsync(trace.fileno())

    global _CLASP_ACTIVE_ROLLOUT, _CLASP_CALL_SEQ
    if _interface_recording_enabled():
        with _CLASP_RECORD_LOCK:
            _CLASP_CALL_SEQ = 0
            _CLASP_SESSION_SEQ.clear()
            _CLASP_ACTIVE_ROLLOUT = {
                "task_id": task.id,
                "benchmark": task.benchmark,
                "thread_id": thread_id,
                "run_id": run_id,
                "log_path": output_dir / "interface_calls.jsonl",
            }

    try:
        inputs = build_inputs(plugin, task.public_input(), thread_id)
        phase = "inference"
        from deerflow.sp.actions.run_policy import active_run_policy

        token = active_run_policy.set(
            plugin.run_policy() if plugin.run_policy else None
        )
        try:
            await asyncio.wait_for(execute(), timeout=settings.timeout)
        finally:
            active_run_policy.reset(token)
        result["native_returned"] = True
        phase = "delivery"
        text, artifact = extract_delivery(
            state, thread_id=thread_id, run_id=run_id, native_returned=True
        )
        result.update(delivery=text, final_artifact=artifact)
        accepted_finish = (
            state.get("sp_current_stage") == "finished"
            and (state.get("sp_last_handler_result") or {}).get("next_step") == "finish"
        )
        result["delivery_source"] = (
            "finish_artifact"
            if artifact
            else "finish_text"
            if accepted_finish
            else "native_text"
        )
        result["delivery_sha256"] = hashlib.sha256(text.encode()).hexdigest()
        result["status"] = "completed"
        if plugin.validate_delivery:
            try:
                plugin.validate_delivery(result)
            except ValueError as exc:
                raise DeliveryError("invalid_delivery", str(exc)) from exc
    except DeliveryError as exc:
        result.update(
            status=failure_status(state) if exc.status == "unfinished" else exc.status,
            detail=str(exc),
        )
    except (json.JSONDecodeError, ValueError) as exc:
        result.update(
            status="input_error" if phase == "input" else "protocol_error",
            detail=type(exc).__name__,
        )
    except (TimeoutError, ConnectionError, ImportError) as exc:
        result.update(status="infrastructure_error", detail=type(exc).__name__)
    except Exception as exc:
        # Do not dump SDK request headers or credentials. Full native state and
        # tool observations are retained independently for diagnosis.
        kind = (
            "input_error"
            if phase == "input"
            else "infrastructure_error"
            if type(exc).__module__.startswith(("openai", "httpx", "httpcore"))
            else "runtime_error"
        )
        result.update(status=kind, detail=type(exc).__name__)
    finally:
        # Use the native cooperative abort signal when workers unwind after
        # timeout or external cancellation; never leave a second agent loop.
        abort.set()
        with _CLASP_RECORD_LOCK:
            _CLASP_ACTIVE_ROLLOUT = None
    result.update(
        elapsed_seconds=time.monotonic() - started,
        native_iterations=state.get("sp_loop_iteration"),
        native_handler_result=json_value(state.get("sp_last_handler_result")),
    )
    (output_dir / "state.json").write_text(
        json.dumps(json_value(state), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    tool_log = (
        get_paths().thread_dir(thread_id, user_id=context["user_id"])
        / "benchmark-tools.jsonl"
    )
    result["tool_events"] = (
        [json.loads(line) for line in tool_log.read_text(encoding="utf-8").splitlines()]
        if tool_log.exists()
        else []
    )
    with (output_dir / "result.json").open("x", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.flush()
        os.fsync(handle.fileno())
    return result
