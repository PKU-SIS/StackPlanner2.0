"""Isolated real DRB generation, local edit and read-only prompt-switch trials."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from evaluate_report_full import ROOT, dump, load_model_profile, run_worker_process, safe


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def worker(args):
    # run_worker_process changes cwd to each case directory, so a relative
    # PYTHONPATH would stop resolving to this checkout in the child process.
    # Put this checkout's harness source ahead of any editable install paths.
    harness_source = ROOT / "backend" / "packages" / "harness"
    sys.path.insert(0, str(harness_source))
    import yaml
    from dotenv import load_dotenv

    load_dotenv(args.env_file)
    # This installation names its DeepSeek credential LLM_API_KEY2.
    if not os.environ.get("LLM_API_KEY") and os.environ.get("LLM_API_KEY2"):
        os.environ["LLM_API_KEY"] = os.environ["LLM_API_KEY2"]
    directory = args.output.resolve()
    os.environ.update(
        DEER_FLOW_PROJECT_ROOT=str(ROOT),
        DEER_FLOW_HOME=str(directory / "runtime"),
        DEER_FLOW_SKILLS_PATH=str(ROOT / "skills"),
    )
    for key in ("NO_PROXY", "no_proxy"):
        os.environ[key] = os.environ.get(key, "") + ",localhost,127.0.0.1,api.deepseek.com"
    config = load_model_profile(args.config, "deepseek")
    config["database"] = {"backend": "sqlite", "sqlite_dir": str(directory / "runtime/db")}
    for tool in config["tools"]:
        if tool["name"] in {"web_search", "web_fetch"}:
            tool.update(use=f"deerflow.community.deepseek_tools.tools:{tool['name']}_tool", api_key="$LLM_API_KEY", timeout=30)
    config_path = directory / "config.yaml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))
    os.environ["DEER_FLOW_CONFIG_PATH"] = str(config_path)

    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    import deerflow.sp.report.context as report_context
    from deerflow.config import get_app_config
    from deerflow.config.paths import get_paths
    from deerflow.runtime.user_context import set_current_user
    from deerflow.sp.report import store as native
    from deerflow.sp.report.assembly import final_binding_error
    from deerflow.sp.report.context import SPReportContextMiddleware
    from deerflow.sp.report.ledger import ReportLedger
    from deerflow.sp.report.prompts import REPORT_CENTRAL_PROMPT
    from deerflow.sp.report.turns.store import ReportTurnStore
    from deerflow.sp.runtime import make_sp_agent

    if not Path(report_context.__file__).resolve().is_relative_to(ROOT.resolve()):
        raise RuntimeError(f"report middleware imported outside this checkout: {report_context.__file__}")

    set_current_user(SimpleNamespace(id="switch-eval", role="admin"))
    app = get_app_config()
    query = json.loads((directory / "query.json").read_text())
    thread = f"switch-{query['id']}"
    outputs = get_paths().sandbox_outputs_dir(thread, user_id="switch-eval")
    current_stage = "initial"
    prompt_calls = []
    augment = SPReportContextMiddleware._augment_request

    def observed_augment(self, request):
        projected = augment(self, request)
        from deerflow.sp.report.turns.adapter import central_context

        system = getattr(projected, "system_message", None)
        text = system.text if system else ""
        raw_content = system.content if system else None
        from deerflow.sp.report.context import _contains_report_prompt

        dialogue = central_context(getattr(request, "state", {}) or {}, getattr(request, "runtime", None))
        from deerflow.sp.report.hooks import _visible_human_messages

        state_humans = _visible_human_messages(getattr(request, "state", {}) or {})
        model_humans = [m for m in getattr(request, "messages", []) if isinstance(m, HumanMessage) and not m.additional_kwargs.get("hide_from_ui")]
        row = dict(
            stage=current_stage,
            time=time.time(),
            initial_prompt=REPORT_CENTRAL_PROMPT in text,
            followup_prompt="<report-followup-mode>" in text,
            content_type=type(raw_content).__name__,
            content_initial_prompt=_contains_report_prompt(raw_content, REPORT_CENTRAL_PROMPT),
            content_followup_prompt=_contains_report_prompt(raw_content, "<report-followup-mode>"),
            system_text_length=len(text),
            system_content_sha256=hashlib.sha256(repr(raw_content).encode()).hexdigest(),
            dialogue_active=dialogue is not None,
            dialogue_turn_status=(dialogue.get("turn") or {}).get("status") if dialogue else None,
            state_latest_human_id=state_humans[-1].id if state_humans else None,
            model_latest_human_id=model_humans[-1].id if model_humans else None,
            state_latest_bound=bool(state_humans and state_humans[-1].additional_kwargs.get("report_dialogue")),
            model_latest_bound=bool(model_humans and model_humans[-1].additional_kwargs.get("report_dialogue")),
            system_sha256=hashlib.sha256(text.encode()).hexdigest(),
        )
        prompt_calls.append(row)
        with (directory / "prompt-modes.jsonl").open("a") as handle:
            handle.write(json.dumps(row) + "\n")
        return projected

    SPReportContextMiddleware._augment_request = observed_augment
    rows = []
    last = {}
    active_checkpoint = None

    def delivered():
        pointer = outputs / "report/current.json"
        if not pointer.exists():
            return None
        report_id = native.read_json(pointer)["report_id"]
        ledger = ReportLedger.load(native.ReportPaths(outputs, report_id))
        if ledger.payload.get("status") != "delivered" or final_binding_error(ledger) is not None:
            return None
        final = ledger.payload.get("delivered") or {}
        path = outputs / final["final_path"].removeprefix("/mnt/user-data/outputs/")
        if not path.is_file() or sha(path) != final.get("sha256"):
            return None
        return ledger, path

    async def run_turn(stage, content, kwargs):
        nonlocal current_stage, last
        current_stage = stage
        target = directory / stage
        target.mkdir(exist_ok=True)
        dump(target / "request.json", dict(query=content, additional_kwargs=kwargs))
        runtime = dict(
            thread_id=thread,
            run_id=f"{thread}-{stage}-{uuid4().hex[:8]}",
            user_id="switch-eval",
            model_name=app.models[0].name,
            thinking_enabled=bool(app.models[0].supports_thinking),
            sp_subagent_thinking_enabled=bool(app.models[0].supports_thinking),
            debug_trace_enabled=True,
            max_concurrent_subagents=6,
            sp_subagent_timeout_seconds=args.turn_timeout - 30,
            sp_central_timeout_seconds=90,
            sp_central_retry_timeout_seconds=60,
            # A completed graph checkpoint is a new user turn. Mirror the
            # Gateway's terminal-turn isolation before processing the message.
            fresh_user_turn_after_terminal=stage != "initial",
        )
        graph_config = {"configurable": runtime, "context": runtime, "recursion_limit": 1600}
        dump(target / "run-config.json", graph_config)
        # Gateway constructs a fresh compiled graph for every user turn. Keep
        # the checkpoint thread but match that lifecycle so middleware and
        # terminal state from a previous invocation cannot short-circuit it.
        graph = make_sp_agent({"configurable": {"thread_id": thread}}, app_config=app)
        graph.checkpointer = active_checkpoint
        before_messages = len(last.get("messages", []))
        before_calls = len(prompt_calls)
        store_before = ReportTurnStore(outputs, user_id="switch-eval", thread_id=thread)
        head_before = store_before.index().get("head")
        baseline_before = delivered()
        baseline_sha = sha(baseline_before[1]) if baseline_before else None
        started = time.monotonic()
        error = None
        try:
            async with asyncio.timeout(args.turn_timeout):
                iterator = graph.astream(
                    {"messages": [HumanMessage(content=content, id=f"{thread}-{stage}", additional_kwargs=kwargs)]},
                    config=graph_config,
                    context=runtime,
                    stream_mode=["values", "custom"],
                ).__aiter__()
                while True:
                    try:
                        mode, data = await asyncio.wait_for(anext(iterator), timeout=300)
                    except StopAsyncIteration:
                        break
                    if mode == "values":
                        last = data
                        dump(target / "state.json", safe(last))
                    with (directory / "events.jsonl").open("a") as handle:
                        handle.write(json.dumps(dict(stage=stage, time=time.time(), mode=mode, data=safe(data)), ensure_ascii=False) + "\n")
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        all_messages = last.get("messages", [])
        current_message_ids = {f"{thread}-{stage}", f"{thread}-{stage}__user"}
        current_position = next(
            (i for i, message in enumerate(all_messages) if getattr(message, "id", None) in current_message_ids),
            None,
        )
        messages = all_messages[current_position:] if current_position is not None else all_messages[before_messages:]
        calls = []
        outcomes = {}
        tokens = 0
        for message in messages:
            usage = getattr(message, "usage_metadata", None) or {}
            tokens += usage.get("total_tokens", 0)
            for call in getattr(message, "tool_calls", []) or []:
                calls.append(dict(id=call["id"], tool=call["name"], args=safe(call["args"])))
            call_id = getattr(message, "tool_call_id", None)
            if call_id:
                outcomes[call_id] = safe(message)
        for call in calls:
            call["outcome"] = outcomes.get(call["id"])
        dump(target / "central-interactions.json", calls)
        accepted = delivered()
        final_sha = sha(accepted[1]) if accepted else None
        if accepted:
            (target / "final-report.md").write_bytes(accepted[1].read_bytes())
            dump(target / "ledger.json", accepted[0].payload)
        modes = prompt_calls[before_calls:]
        expected_followup = stage != "initial"
        current_message_seen = current_position is not None and getattr(all_messages[current_position], "type", None) == "human"
        store = ReportTurnStore(outputs, user_id="switch-eval", thread_id=thread)
        index = store.index()
        turn_id = index["requests"].get(f"{thread}-{stage}") or index["requests"].get(f"{thread}-{stage}__user")
        turn = store.inspect(turn_id) if turn_id else None
        row = dict(
            stage=stage,
            query=content,
            error=error,
            elapsed_seconds=round(time.monotonic() - started, 1),
            native_delivered=bool(accepted),
            final_sha256=final_sha,
            central_tokens=tokens,
            prompt_calls=len(modes),
            prompt_mode_ok=bool(modes) and all(item["followup_prompt"] == expected_followup and item["initial_prompt"] != expected_followup for item in modes),
            current_message_seen=current_message_seen,
            stage_executed=bool(modes) and current_message_seen,
            turn=turn,
            head=index.get("head"),
            head_before=head_before,
            baseline_sha256=baseline_sha,
            report_sha_changed=bool(final_sha and baseline_sha and final_sha != baseline_sha),
            read_only_kept_version=bool(stage.startswith("read_only") and final_sha == baseline_sha and index.get("head") == head_before and turn and turn.get("status") == "read_only"),
            requested_edit_marker_present=bool(stage.startswith("local_edit") and accepted and args.edit_marker in accepted[1].read_text()),
            delegates=[call for call in calls if call["tool"] == "sp_delegate"],
            last_handler=safe(last.get("sp_last_handler_result")),
        )
        if stage == "initial":
            row["stage_pass"] = row["native_delivered"] and row["prompt_mode_ok"]
        elif stage.startswith("local_edit"):
            row["stage_pass"] = row["stage_executed"] and row["prompt_mode_ok"] and row["report_sha_changed"] and row["requested_edit_marker_present"]
        elif stage.startswith("read_only"):
            row["stage_pass"] = row["stage_executed"] and row["prompt_mode_ok"] and row["read_only_kept_version"]
        dump(target / "metrics.json", row)
        rows.append(row)
        dump(directory / "results.json", rows)
        print(json.dumps({key: value for key, value in row.items() if key not in {"delegates", "turn", "last_handler", "query"}}), flush=True)
        return accepted

    async def run():
        nonlocal active_checkpoint
        async with AsyncSqliteSaver.from_conn_string(str(directory / "checkpoints.sqlite")) as checkpoint:
            active_checkpoint = checkpoint
            accepted = delivered()
            if not args.followup_only:
                accepted = await run_turn("initial", query["prompt"], {"report_length": query["report_length"]})
            if not accepted:
                dump(directory / "followup-skipped.json", {"reason": "No verified accepted native delivery; no artificial baseline import"})
                return
            ledger, original = accepted
            original_sha = sha(original)
            tree = native.read_json(Path(ledger.payload["tree"]["path"]))
            node = next(item for item in tree["nodes"] if item.get("kind") == "writable")
            title = node["title"]
            edit = (
                f"只修改现有章节【{title}】（node_id={node['node_id']}）：在该节末尾新增一个自然段，"
                f"以{args.edit_marker}开头，用两句话提醒读者区分资料中的事实和报告作者的建议。"
                "只使用已经保存的材料，不新增检索、不改变章节树；保留该节其他原文和全部其他章节。"
            )
            binding = {"enabled": True, "report_id": ledger.payload["report_id"]}
            if not args.readonly_only:
                await run_turn("local_edit" + args.stage_suffix, edit, {"report_dialogue": binding})
            if not args.two_turns and not args.edit_only:
                readonly = "只读回答：当前被绑定的已接受报告ID和活动版本ID分别是什么？不要修改正文、不新检索、不生成新版本。"
                await run_turn("read_only" + args.stage_suffix, readonly, {"report_dialogue": binding})
            dump(directory / "original-sha-check.json", dict(before=original_sha, after=sha(original), unchanged=original_sha == sha(original)))

    asyncio.run(run())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--ids", default="9,11,22,31,42")
    parser.add_argument("--turn-timeout", type=int, default=1200)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--followup-only", action="store_true", help="Resume an existing case checkpoint for diagnosis")
    parser.add_argument("--readonly-only", action="store_true", help="Run only the read-only follow-up during diagnosis")
    parser.add_argument("--edit-only", action="store_true", help="Run only the local-edit follow-up during diagnosis")
    parser.add_argument("--edit-marker", default="【阅读提示】", help="Distinct marker for the requested local-edit paragraph")
    parser.add_argument("--stage-suffix", default="", help="Use distinct output stage names for a follow-up replay")
    parser.add_argument("--two-turns", action="store_true", help="Run only initial generation and one local edit")
    args = parser.parse_args()
    if args.worker:
        worker(args)
        return
    from deerflow.sp.report.length import contract_for_band

    queries = {item["id"]: item for item in map(json.loads, (ROOT / "query.jsonl").read_text().splitlines())}
    ids = [int(item) for item in args.ids.split(",")]
    if any(queries[item].get("language") != "zh" for item in ids):
        parser.error("All selected queries must be Chinese DRB cases")
    args.output.mkdir(parents=True, exist_ok=False)
    stages = ["initial", "local_edit"] if args.two_turns else ["initial", "local_edit", "read_only"]
    dump(
        args.output / "manifest.json",
        dict(
            ids=ids,
            model_profile="deepseek",
            length_band=10000,
            stages=stages,
            concurrency=1,
            scope="Native graph and SQLite; no Gateway/browser; observability wrapper only",
        ),
    )
    hashes = {str(path.relative_to(ROOT)): sha(path) for prefix in ("backend/packages/harness/deerflow", "skills/report-multiturn", "skills/public") for path in (ROOT / prefix).rglob("*") if path.suffix in {".py", ".md"}}
    dump(args.output / "source-hashes.json", hashes)
    for case_id in ids:
        directory = args.output / str(case_id)
        directory.mkdir()
        dump(directory / "query.json", {**queries[case_id], "report_length": contract_for_band(10000)})
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--worker",
            "--output",
            str(directory.resolve()),
            "--config",
            str(args.config.resolve()),
            "--env-file",
            str(args.env_file.resolve()),
            "--turn-timeout",
            str(args.turn_timeout),
        ]
        if args.two_turns:
            command.append("--two-turns")
        with (directory / "worker.log").open("w") as log:
            result = run_worker_process(command, directory=directory.resolve(), log=log, timeout_seconds=args.turn_timeout * 3 + 90, no_progress_seconds=360)
        dump(directory / "process-result.json", result)
        print(json.dumps(dict(case=case_id, **result)), flush=True)


if __name__ == "__main__":
    main()
