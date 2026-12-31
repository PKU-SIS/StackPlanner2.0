"""Opt-in native tender profile; service calls require an explicit live flag."""

import argparse
import asyncio
import json
import os
import shutil
import threading
import time
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

APP = Path(__file__).resolve().parent
ROOT = APP.parent


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n"
    )
    temporary.replace(path)


def initialize(directory, case):
    load_dotenv(APP / ".env", override=False)
    snapshot = os.getenv("TENDER_SNAPSHOT_FILE")
    local = os.getenv("TENDER_LOCAL_QWEN") == "1"
    model_key = "VLLM_API_KEY" if local else "DEEPSEEK_API_KEY"
    required = (
        (model_key,) if snapshot else (model_key, "RAGFLOW_API_URL", "RAGFLOW_API_KEY")
    )
    missing = [name for name in required if not os.getenv(name, "").strip()]
    if missing:
        raise ValueError("Missing environment variables: " + ", ".join(missing))
    config_file = APP / "config.yaml"
    if not config_file.is_file():
        config_file = APP / "config.example.yaml"
    os.environ.update(
        DEER_FLOW_CONFIG_PATH=str(config_file),
        DEER_FLOW_PROJECT_ROOT=str(ROOT),
        DEER_FLOW_HOME=str(directory / "runtime"),
        DEER_FLOW_LLM_REQUEST_TIMEOUT_SECONDS="540" if local else "300",
    )
    from tender_audit.observability import AuditTrace
    from tender_audit.tools import RagTool, configure
    from tender_audit.control import ResearchControl
    from tender_audit.evidence import EvidenceLedger
    from tender_audit.profile import AuditProfile
    from deerflow.config.app_config import AppConfig, set_app_config

    secrets = (os.environ[model_key], os.getenv("RAGFLOW_API_KEY", ""))
    trace = AuditTrace(directory, secrets=secrets)
    if local:
        import yaml

        settings = yaml.safe_load(config_file.read_text())
        model = settings["models"][0]
        model.update(
            model=os.environ["DCC_MODEL_NAME"],
            base_url=os.environ["DCC_MODEL_BASE_URL"],
            api_key=os.environ[model_key],
            use="deerflow.models.vllm_provider:VllmChatModel",
            temperature=0,
            timeout=480,
            disable_streaming=True,
            # The executor merges repetition_penalty into the base extra_body.
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
            when_thinking_enabled={
                "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}
            },
            when_thinking_disabled={
                "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}
            },
        )
        model["name"] = "local-qwen"
        model["display_name"] = "Local Qwen"
        for role in settings["subagents"]["agents"].values():
            role["model"] = "local-qwen"
        app = AppConfig.model_validate(settings)
    else:
        app = AppConfig.from_file(config_file)
    payload = app.model_dump(mode="python")
    payload["skills"]["path"] = str(APP / "skills")
    payload["models"][0]["callbacks"] = [trace]
    payload["memory"].update(enabled=False, injection_enabled=False)
    payload["summarization"]["enabled"] = False
    payload["title"]["enabled"] = False
    payload["tool_output"]["exempt_tools"] = list(
        dict.fromkeys([*payload["tool_output"]["exempt_tools"], "local_search_tool"])
    )
    app = AppConfig.model_validate(payload)
    set_app_config(app)
    identity = "tender-audit-" + uuid4().hex
    user = "default"
    from deerflow.config.paths import get_paths

    get_paths().ensure_thread_dirs(identity, user_id=user)
    outputs = get_paths().sandbox_outputs_dir(identity, user_id=user)
    transport = None
    if snapshot:
        import httpx
        from tender_audit.snapshot import Snapshot

        transport = httpx.MockTransport(
            Snapshot(Path(snapshot), case.dataset_id).respond
        )
    url = (
        "https://snapshot.invalid"
        if snapshot
        else os.environ["RAGFLOW_API_URL"].rstrip("/")
    )
    if not url.endswith("/api/v1/retrieval"):
        url += "/api/v1/retrieval"
    control = ResearchControl()
    ledger = EvidenceLedger(case.dataset_id, outputs)
    rag = RagTool(
        url,
        os.getenv("RAGFLOW_API_KEY", "snapshot"),
        case.dataset_id,
        trace,
        outputs,
        transport=transport,
        control=control,
        ledger=ledger,
    )
    profile = AuditProfile(
        case,
        ledger,
        control,
        trace,
        context_window=int(os.environ.get("TENDER_CONTEXT_WINDOW", "1048576")),
    )
    profile.snapshot_mode = bool(snapshot)
    profile.constrained = local and os.getenv("TENDER_JSON_MODE") == "1"
    configure(trace, rag)
    from deerflow.models import create_chat_model

    model = create_chat_model(
        app.models[0].name, thinking_enabled=True, app_config=app, attach_tracing=False
    )
    actual = {
        "model": model.model_name,
        "provider_class": type(model).__name__,
        "sdk_max_retries": model.max_retries,
        "client_max_retries": model.root_client.max_retries,
        "timeout": str(model.request_timeout),
        "max_tokens": model.max_tokens,
        "thinking": not local,
        "json_mode_without_tools": profile.constrained,
        "retrieval": "snapshot_bm25" if snapshot else "ragflow",
        "connection_header": dict(model.default_headers or {}).get("Connection"),
        "framework_file": __import__(
            "deerflow.sp.runtime", fromlist=["make_sp_agent"]
        ).__file__,
        "explicit_default_off_hooks": True,
        "summarization": False,
        "post_read_verification": False,
        "extra_JSON_repair": False,
    }
    if (
        actual["sdk_max_retries"]
        or actual["client_max_retries"]
        or actual["max_tokens"] != 8192
    ):
        raise ValueError("Tender audit requires max_retries=0 and max_tokens=8192")
    save(directory / "runtime-model-settings.json", actual)
    save(directory / "effective_config.json", trace.safe(app.model_dump(mode="python")))
    return app, trace, rag, identity, outputs, profile


def selected_report(state, run_id):
    selected = state.get("sp_last_final_artifact_ref")
    if state.get("sp_current_stage") != "finished" or not selected:
        return None
    for k, ref in (state.get("sp_current_artifact_refs") or {}).items():
        if (
            k in {"report", "report_revision", "final_report"}
            and isinstance(ref, dict)
            and ref.get("run_id") == run_id
            and (ref.get("metadata") or {}).get("target_agent") == "reporter"
            and selected
            in {
                ref.get("artifact_id"),
                ref.get("virtual_path"),
                ref.get("workspace_path"),
            }
        ):
            return ref
    return None


async def run(directory, case):
    app, trace, rag, thread, outputs, profile = initialize(directory, case)
    from deerflow.sp.runtime import make_sp_agent
    from deerflow.runtime.journal import RunJournal
    from deerflow.runtime.events.store.jsonl import JsonlRunEventStore
    from langchain_core.messages import HumanMessage
    from tender_audit.cases import validate_result

    class SanitizedStore(JsonlRunEventStore):
        async def put_batch(self, events):
            return await super().put_batch([trace.safe(x) for x in events])

    run_id = uuid4().hex
    journal = RunJournal(run_id, thread, SanitizedStore(directory / "native-events"))
    abort = threading.Event()
    context = {
        "thread_id": thread,
        "run_id": run_id,
        "user_id": "default",
        "thinking_enabled": True,
        "sp_subagent_thinking_enabled": True,
        "sp_subagent_max_tokens": 8192,
        "non_interactive": True,
        "sp_central_timeout_seconds": 180,
        "sp_central_retry_timeout_seconds": 120,
        "debug_trace_enabled": True,
        "__run_journal": journal,
        "__run_abort_event": abort,
    }
    config = {
        "configurable": {
            "thread_id": thread,
            "run_id": run_id,
            "task_id": f"case_{case.case_id:02d}",
            "benchmark": "tender_audit",
            "sp_interface_calls_path": str(directory / "interface_calls.jsonl"),
            "user_id": "default",
            "model_name": app.models[0].name,
            "thinking_enabled": True,
            "sp_subagent_thinking_enabled": True,
            "sp_subagent_max_tokens": 8192,
            "non_interactive": True,
            "sp_central_timeout_seconds": 180,
            "sp_central_retry_timeout_seconds": 120,
            "sp_skip_empty_memory_preflight": True,
        },
        "context": context,
        "callbacks": [trace, journal],
        "recursion_limit": 512,
    }
    for settings in (context, config["configurable"]):
        settings.update(
            sp_enable_post_read_verification=False,
            sp_monotonic_post_read_fallback=False,
            sp_max_post_read_verifications=0,
            sp_skip_empty_memory_preflight=True,
            max_concurrent_subagents=1,
        )
    # Public output mode selects native Artifact delivery, without output_schema
    # or the native model-driven format-correction hook.
    task = (
        case.user_input()
        + f"\n本任务专用Skill为tender-audit。每次委派均保留完整原规则。上面的审核 JSON 契约用于最终 Reporter；Researcher 的本阶段产物只按研究交接契约交付。Reporter文件名为audit-case-{case.case_id:02d}.json。"
    )
    state_input = {
        "messages": [HumanMessage(content=task)],
        "sp_task_contract": {
            "version": 1,
            "mode": "tender_audit",
            "authoritative": True,
            "immutable": True,
            "delivery_mode": "artifact",
            "output_file_extension": ".json",
            "original_issue": case.task_context(),
            "acceptance_policy": case.report_instructions(),
        },
    }
    save(directory / "input.json", case.public_dict())
    save(directory / "public-contract.json", state_input["sp_task_contract"])
    from tender_audit.delivery import diagnose, failure_stage

    start = time.monotonic()
    budget = float(os.getenv("TENDER_AUDIT_RULE_TIMEOUT_SECONDS", "1800"))
    profile.deadline = start + budget
    profile.reserve_seconds = min(300, budget * 0.3)
    state = {}
    error = None
    iterator = None
    stop = None
    from deerflow.models.interface_recorder import sp_record_rollout

    binding = profile.bind()
    binding.__enter__()
    record_scope = sp_record_rollout(
        task_id=f"case_{case.case_id:02d}",
        benchmark="tender_audit",
        thread_id=thread,
        run_id=run_id,
        log_path=directory / "interface_calls.jsonl",
    )
    record_scope.__enter__()
    try:
        graph = make_sp_agent(config, app_config=app, extensions=profile.extensions())
        save(directory / "native-policy.json", trace.safe(graph.metadata))
        iterator = graph.astream(
            state_input,
            config=config,
            context=context,
            stream_mode=["values", "custom"],
        ).__aiter__()
        async with asyncio.timeout(budget):
            pending = asyncio.create_task(anext(iterator))
            try:
                while True:
                    done, _ = await asyncio.wait({pending}, timeout=1)
                    if not done:
                        if time.monotonic() - trace.last_progress > (
                            600 if os.getenv("TENDER_LOCAL_QWEN") == "1" else 360
                        ):
                            stop = "no_progress_timeout"
                            raise TimeoutError(
                                "No observable progress within the configured window"
                            )
                        continue
                    try:
                        kind, payload = pending.result()
                    except StopAsyncIteration:
                        break
                    if kind == "values":
                        state = payload
                    else:
                        trace.event("native.custom", payload=payload)
                    pending = asyncio.create_task(anext(iterator))
            finally:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
    except Exception as exc:
        error = trace.safe(type(exc).__name__ + ": " + str(exc))
        stop = stop or (
            "timeout" if isinstance(exc, TimeoutError) else "execution_error"
        )
    finally:
        abort.set()
        if iterator is not None:
            try:
                await iterator.aclose()
            except Exception:
                pass
        record_scope.__exit__(None, None, None)
        binding.__exit__(None, None, None)
        trace.close_pending(error or "Run ended without terminal callback")
        await journal.flush()
    ref = selected_report(state, run_id)
    raw = ""
    if ref:
        virtual = ref.get("virtual_path", "")
        if not virtual.startswith("/mnt/user-data/outputs/"):
            raise ValueError("Unexpected artifact location")
        source = (outputs / virtual.removeprefix("/mnt/user-data/outputs/")).resolve()
        if not source.is_relative_to(outputs.resolve()):
            raise ValueError("Report outside this audit directory")
        raw = source.read_text()
        (directory / "artifacts").mkdir(exist_ok=True)
        shutil.copy2(source, directory / "artifacts" / source.name)
    validation = validate_result(raw, case)
    status = (
        "completed"
        if not error and ref is not None and validation["valid"]
        else "failed"
        if error
        else "invalid_result"
    )
    (directory / "artifact_raw.json").write_text(raw)
    if status == "completed":
        save(directory / "result.json", validation["parsed_result"])
    save(directory / "validation.json", validation)
    save(directory / "final_state.json", trace.safe(state))
    metrics = trace.metrics(time.monotonic() - start)
    metrics["retrieval_control"] = rag.metrics()
    code = diagnose(state, bool(ref), stop, validation["valid"])
    if profile.control.failed_queries and not ref and code != "RULE_TIMEOUT":
        code = "SOURCE_ACCESS_FAILED"
    metrics.update(
        failure_code=code,
        failure_stage=failure_stage(
            code, trace.model_records[-1]["agent"] if trace.model_records else None
        ),
        last_model_agent=trace.model_records[-1]["agent"]
        if trace.model_records
        else None,
        attempts=profile.attempts,
        control_retries=sorted(profile.control_retries),
        remaining_seconds=max(0, profile.deadline - time.monotonic()),
        model_timeouts=sum(
            "timeout" in str(r.get("error_type", "")).lower()
            or (r.get("error_type") == "CancelledError" and r["duration_ms"] >= 299000)
            for r in trace.model_records
        ),
        business_limits=profile.unresolved,
        retrieval="snapshot_bm25" if os.getenv("TENDER_SNAPSHOT_FILE") else "ragflow",
        case_id=case.case_id,
        status=status,
        error=error,
        stop_reason=stop or ("finished" if ref else "native_stop_without_finish"),
        native_finish_observed=bool(ref),
        artifact_ref=ref,
        json_valid=validation["json_valid"],
        schema_valid=validation["schema_valid"],
        validation_policy=validation["validation_policy"],
        evidence_evaluated=False,
    )
    save(directory / "metrics.json", metrics)
    summary = {
        "case_id": case.case_id,
        "failure_code": code,
        "failure_stage": metrics["failure_stage"],
        "status": status,
        "duration_seconds": metrics["duration_seconds"],
        "stop_reason": metrics["stop_reason"],
        "error": error,
        "llm_totals": metrics["llm_totals"],
        "ragflow_calls": metrics["tools"]["ragflow_calls"],
        "snapshot_calls": metrics["tools"]["snapshot_calls"],
        "json_valid": validation["json_valid"],
        "attempt_dir": str(directory),
    }
    save(directory / "attempt-summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description="Run one isolated tender audit")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--enable-live-audit", action="store_true")
    args = parser.parse_args()
    if not args.enable_live_audit:
        parser.error("Use --enable-live-audit to contact the configured services")
    from tender_audit.run import OUTPUT_ROOT, load_cases

    cases = load_cases(args.input)
    if len(cases) != 1:
        parser.error("Each worker accepts exactly one audit")
    directory = args.output.resolve()
    if OUTPUT_ROOT.resolve() not in directory.parents:
        parser.error("Expected a new directory under " + str(OUTPUT_ROOT))
    directory.mkdir(parents=True, exist_ok=False)
    result = asyncio.run(run(directory, cases[0]))
    return 0 if result["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
