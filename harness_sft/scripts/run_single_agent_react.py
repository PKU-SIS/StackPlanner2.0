"""Single-Agent Tool-Use (ReAct) Baseline Runner on identical SP2 sandbox & PublicTask inputs.

Gives a single agent the exact same sandbox tools (ls, read_file, glob, grep, write_file,
str_replace, bash, plus benchmark-specific tools like clause_check_passages) WITHOUT any
multi-agent Central/Specialist hierarchy, enabling strict "Harness vs. No-Harness" comparisons
scored by the exact official `evaluate_sp_benchmarks.py` offline evaluator.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import sys
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

HARNESS_ROOT = Path("/data/pkuiti/qiuzh/harness-sft")
REPO_ROOT = HARNESS_ROOT / "repo/StackPlanner2.0"

sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend/packages/harness"))

from dcc_harness.datasets.benchmark_plugins import build_inputs, resolve_dataset_plugin
from dcc_harness.datasets.benchmarks import Task, load_tasks, validate_disjoint
from dcc_harness.evaluation.benchmark_runner import Settings, effective_app, json_value
from dcc_harness.evaluation.benchmarks import DELIVERY_CONTRACT, PROTOCOL
from dcc_harness.evaluation.offline import task_identity, write_json


async def run_single_agent_task(task: Task, settings: Settings, *, attempt_dir: Path, max_turns: int = 64) -> dict:
    from deerflow.agents.lead_agent.agent import _make_lead_agent
    from deerflow.config.app_config import AppConfig, set_app_config
    from deerflow.config.paths import get_paths
    from deerflow.runtime.user_context import reset_current_user, set_current_user
    from deerflow.sandbox.sandbox_provider import reset_sandbox_provider
    from deerflow.utils.messages import message_to_text

    identity = uuid4().hex
    user_token = set_current_user(SimpleNamespace(id=f"react-{identity}"))
    try:
        plugin = resolve_dataset_plugin(task.benchmark, settings.dataset_plugins)
        attempt_dir.mkdir(parents=True, exist_ok=False)
        thread_id, run_id = f"react-{identity}", f"run-{identity}"
        app = effective_app(settings, task.benchmark)
        # Strip SP-specific central_control_channel request adapter while keeping all plugin tools/skills
        app_payload = app.model_dump(mode="python")
        if app_payload.get("models"):
            app_payload["models"][0].pop("request_adapter_spec", None)
        app = AppConfig.model_validate(app_payload)
        set_app_config(app)
        reset_sandbox_provider()

        run_cfg = {
            "configurable": {
                "thread_id": thread_id,
                "run_id": run_id,
                "user_id": f"react-{identity}",
                "model_name": app.models[0].name,
                "thinking_enabled": settings.thinking == "enabled",
                "subagent_enabled": False,
                "is_plan_mode": False,
                "non_interactive": True,
            }
        }
        inputs = build_inputs(plugin, task.public_input(), thread_id)
        graph = _make_lead_agent(
            run_cfg,
            app_config=app,
            extra_tools=[],
            prompt_prefix=(
                "You are a standalone compliance auditing agent with direct access to local file and bash tools. "
                "Inspect all required source files in /mnt/user-data/uploads/ thoroughly, use Python via bash when "
                "helpful to verify numerical calculations or verbatim quotations, and deliver the final answer in the "
                "exact format requested by the task prompt. Do not ask clarifying questions."
            ),
            include_base_tools=True,
            include_base_prompt=True,
            inject_long_term_memory=False,
            control_plane_only=False,
        )

        started = time.monotonic()
        state: dict = {}
        result = {
            "task_id": task.id,
            "benchmark": task.benchmark,
            "split": task.split,
            "protocol": PROTOCOL,
            "agent_mode": "single_agent_react",
            "thread_id": thread_id,
            "run_id": run_id,
            "status": "unfinished",
            "detail": "",
            "input_sha256": task.input_sha256(),
            "tool_events": [],
        }
        stream_ctx = {
            **run_cfg["configurable"],
            "app_config": app,
            "is_subagent": False,
        }
        try:
            async def _exec():
                nonlocal state
                with (attempt_dir / "trace.jsonl").open("x", encoding="utf-8") as trace:
                    async for kind, payload in graph.astream(
                        inputs,
                        config={"configurable": dict(run_cfg["configurable"]), "recursion_limit": 480},
                        context=stream_ctx,
                        stream_mode=["values"],
                    ):
                        if kind == "values":
                            state = payload
                        trace.write(json.dumps({"kind": kind, "data": json_value(payload)}, ensure_ascii=False) + "\n")

            await asyncio.wait_for(_exec(), timeout=settings.timeout)
            td_outputs = ((state.get("thread_data") or {}).get("outputs_path") if isinstance(state, dict) else None)
            outputs_dir = Path(td_outputs) if td_outputs else (Path(os.environ["DEER_FLOW_HOME"]) / "users" / f"react-{identity}" / "threads" / thread_id / "user-data" / "outputs")
            if not outputs_dir.exists():
                outputs_dir = get_paths().sandbox_outputs_dir(thread_id)
            delivery_text = ""
            delivery_source = "native_text"
            artifact_path: Path | None = None
            if task.benchmark == "clause" and outputs_dir.exists():
                json_files = sorted(
                    [p for p in outputs_dir.glob("*.json") if p.is_file()],
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                if json_files:
                    artifact_path = json_files[0]
                    delivery_text = artifact_path.read_text(encoding="utf-8")
                    delivery_source = "finish_artifact"
            if not delivery_text:
                msgs = state.get("messages") or []
                for m in reversed(msgs):
                    if getattr(m, "type", None) == "ai" and not getattr(m, "tool_calls", None):
                        txt = message_to_text(m).strip()
                        if txt:
                            delivery_text = txt
                            break
            if delivery_text:
                digest = hashlib.sha256(delivery_text.encode("utf-8")).hexdigest()
                result["delivery"] = delivery_text
                result["delivery_sha256"] = digest
                result["delivery_source"] = delivery_source
                result["native_returned"] = True
                if artifact_path is not None:
                    result["final_artifact"] = {
                        "artifact_id": f"react_{identity[:16]}",
                        "type": "generated_file",
                        "virtual_path": f"/mnt/user-data/outputs/{artifact_path.name}",
                        "thread_id": thread_id,
                        "run_id": run_id,
                        "is_current": True,
                        "content_hash": digest,
                        "observed_sha256": digest,
                        "integrity": "native_existing_file_snapshot",
                        "metadata": {
                            "registered_existing_file": True,
                            "completion_status": "complete",
                            "clause_file_sha256": digest,
                        },
                    }
                result["status"] = "completed"
                try:
                    if plugin.validate_delivery:
                        plugin.validate_delivery(result)
                    elif plugin.parse_answer:
                        plugin.parse_answer(task.public_input(), delivery_text)
                except Exception as exc:
                    result["status"] = "invalid_delivery"
                    result["detail"] = f"{type(exc).__name__}: {exc}"
        except asyncio.TimeoutError:
            result["status"] = "timeout"
        except Exception as exc:
            result["status"] = "runtime_error"
            result["detail"] = f"{type(exc).__name__}: {exc}"
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        (attempt_dir / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return result
    finally:
        reset_current_user(user_token)


async def main_async(args) -> int:
    os.environ["DEER_FLOW_HOME"] = str((args.run_dir / "native-state").resolve())
    args.run_dir.mkdir(parents=True, exist_ok=True)
    tasks = load_tasks(args.tasks)
    if args.benchmark:
        tasks = [t for t in tasks if t.benchmark == args.benchmark]
    validate_disjoint(tasks)
    settings = Settings(
        config=str(args.config.resolve()),
        base_url=args.base_url,
        model=args.model,
        api_key_env=args.api_key_env,
        max_iterations=16,
        max_tokens=args.max_tokens,
        timeout=args.timeout,
        temperature=0.0,
        top_p=1.0,
        seed=args.seed,
        thinking=args.thinking,
        recover_qwen_tool_calls=args.recover_qwen_tool_calls,
        dataset_plugins=tuple(args.dataset_plugin),
    )

    manifest_path = args.run_dir / "manifest.json"
    if not manifest_path.exists():
        manifest = {
            "protocol": PROTOCOL,
            "phase": "inference",
            "delivery_contract": DELIVERY_CONTRACT,
            "agent_mode": "single_agent_react",
            "dataset_source": args.dataset_source,
            "task_inputs": [task_identity(t) for t in tasks],
            "settings": {
                "config": args.config.name,
                "base_url": args.base_url,
                "model": args.model,
                "max_tokens": args.max_tokens,
                "timeout": args.timeout,
                "seed": args.seed,
                "thinking": args.thinking,
                "dataset_plugins": list(args.dataset_plugin),
            },
            "python": platform.python_version(),
            "platform": platform.system(),
        }
        write_json(manifest_path, manifest)

    preds_path = args.run_dir / "predictions.jsonl"
    seen = set()
    if preds_path.exists():
        for line in preds_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                seen.add(json.loads(line)["task_id"])

    for idx, task in enumerate(tasks):
        if task.id in seen:
            continue
        attempt_dir = args.run_dir / "attempts" / f"{idx:04d}"
        if attempt_dir.exists():
            attempt_dir = args.run_dir / "attempts" / f"{idx:04d}_{int(time.time())}"
        res = await run_single_agent_task(task, settings, attempt_dir=attempt_dir)
        with preds_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(res, ensure_ascii=False) + "\n")
        print(json.dumps({"task_id": task.id, "status": res["status"], "sec": res["elapsed_seconds"]}), flush=True)

    rows = [json.loads(l) for l in preds_path.read_text(encoding="utf-8").splitlines() if l.strip()] if preds_path.exists() else []
    completed = sum(1 for r in rows if r["status"] == "completed")
    summary = {
        "protocol": PROTOCOL,
        "phase": "inference",
        "agent_mode": "single_agent_react",
        "tasks": len(tasks),
        "predictions": len(rows),
        "completed": completed,
        "prediction_coverage": len(rows) / len(tasks) if tasks else 0.0,
        "completion_rate": completed / len(tasks) if tasks else 0.0,
        "status_counts": dict(Counter(r["status"] for r in rows)),
        "complete_split": completed == len(tasks) and len(rows) == len(tasks),
        "dataset_source": args.dataset_source,
        "run_dir": str(args.run_dir),
    }
    write_json(args.run_dir / "report.json", summary)
    return 0 if completed == len(tasks) else 2


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tasks", type=Path, required=True)
    p.add_argument("--benchmark", default=None)
    p.add_argument("--dataset-source", default="single-react")
    p.add_argument("--run-dir", type=Path, required=True)
    p.add_argument("--config", type=Path, default=HARNESS_ROOT / "clasp_benchmarks.yaml")
    p.add_argument("--dataset-plugin", action="append", default=[])
    p.add_argument("--base-url", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--api-key-env", default="DCC_MODEL_API_KEY")
    p.add_argument("--max-tokens", type=int, default=4096)
    p.add_argument("--timeout", type=float, default=900.0)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--thinking", choices=("enabled", "disabled"), default="disabled")
    p.add_argument("--recover-qwen-tool-calls", action="store_true")
    return asyncio.run(main_async(p.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
