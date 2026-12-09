"""Full native Central report graph, isolated cases, explicit off-peak start gate."""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from evaluate_report_outline import ROOT, dump

MODEL_PROFILES = ("deepseek", "qwen27", "qwen-a3b")


def read_profile(profile):
    import yaml

    if profile == "deepseek":
        return {}
    path = Path(__file__).with_name("report-models") / f"{profile}.yaml"
    return yaml.safe_load(path.read_text())


def load_model_profile(config_path, profile, *, grammar_python=None):
    import yaml

    config = yaml.safe_load(config_path.read_text())
    overlay = read_profile(profile)
    if overlay:
        config["models"] = overlay["models"]
        current = config.get("subagents") or {}
        selected = overlay["subagents"]
        valid_models = {"inherit", *(model["name"] for model in config["models"])}
        agents = {}
        for name, options in (current.get("agents") or {}).items():
            options = dict(options)
            if options.get("model") not in valid_models:
                options.pop("model", None)
            agents[name] = options
        for name, options in selected["agents"].items():
            agents[name] = {**agents.get(name, {}), **options}
        config["subagents"] = {
            **current,
            **selected,
            "agents": agents,
        }
        if profile == "qwen-a3b" and grammar_python:
            config["models"][0]["tool_grammar_python"] = grammar_python
    return config


def safe(value):
    if hasattr(value, "tool_calls"):
        return {k: safe(getattr(value, k, None)) for k in ("type", "content", "tool_calls", "invalid_tool_calls", "usage_metadata")}
    if isinstance(value, dict):
        return {str(k): safe(v) for k, v in value.items() if not any(word in str(k).lower() for word in ("api_key", "secret", "password", "reasoning", "thinking", "chain_of_thought"))}
    if isinstance(value, (list, tuple)):
        return [safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "model_dump"):
        return safe(value.model_dump())
    return str(value)


def run_worker_process(command, *, directory, log, timeout_seconds, no_progress_seconds=300, poll_seconds=1, terminate_grace_seconds=5):
    """Enforce deadlines outside the graph, including blocked cancellation paths."""
    process = subprocess.Popen(command, cwd=directory, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    began = last_progress = time.monotonic()
    stamp = None
    stop_reason = None
    events = directory / "events.jsonl"

    def stop():
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=terminate_grace_seconds)
        except subprocess.TimeoutExpired:
            pass
        # Also reap descendants which may outlive the process-group leader.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()

    try:
        while process.poll() is None:
            now = time.monotonic()
            if events.exists():
                info = events.stat()
                current = (info.st_mtime_ns, info.st_size)
                if current != stamp:
                    stamp = current
                    last_progress = now
            if now - began >= timeout_seconds:
                stop_reason = "hard_timeout"
            elif now - last_progress >= no_progress_seconds:
                stop_reason = "no_progress_timeout"
            if stop_reason:
                stop()
                break
            time.sleep(poll_seconds)
    except BaseException:
        stop()
        raise
    return {"returncode": process.returncode, "stop_reason": stop_reason, "elapsed_seconds": round(time.monotonic() - began, 2)}


def worker(directory, not_before, timeout, *, profile="deepseek", config_source=None, grammar_python=None, no_progress_timeout=None):
    if time.time() < not_before:
        raise RuntimeError("Off-peak gate: model calls are not allowed yet")
    import yaml
    from dotenv import load_dotenv

    config_source = config_source or ROOT / "config.yaml"
    load_dotenv(config_source.parent / ".env")
    runtime_temp = directory / "tmp"
    runtime_temp.mkdir(exist_ok=True)
    if profile != "deepseek" and os.environ.get("QWEN_ADAPTER_TRACE_DIR"):
        os.environ["QWEN_ADAPTER_TRACE_DIR"] = str(directory / "transport")
    os.environ.update(
        TMPDIR=str(runtime_temp),
        DEER_FLOW_PROJECT_ROOT=str(ROOT),
        DEER_FLOW_HOME=str(directory / "runtime"),
        DEER_FLOW_SKILLS_PATH=str(ROOT / "skills"),
    )
    for key in ("NO_PROXY", "no_proxy"):
        os.environ[key] = os.environ.get(key, "") + ",localhost,127.0.0.1,api.deepseek.com"
    config = load_model_profile(config_source, profile, grammar_python=grammar_python)
    config["database"] = {"backend": "sqlite", "sqlite_dir": str(directory / "runtime/db")}
    for tool in config["tools"]:
        if tool["name"] in {"web_search", "web_fetch"}:
            tool.update(use=f"deerflow.community.deepseek_tools.tools:{tool['name']}_tool", api_key="$LLM_API_KEY", timeout=30)
            if tool["name"] == "web_search":
                tool["max_results"] = 10
    config_path = directory / "config.yaml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False))
    os.environ["DEER_FLOW_CONFIG_PATH"] = str(config_path)
    from types import SimpleNamespace

    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    from deerflow.config import get_app_config
    from deerflow.config.paths import get_paths
    from deerflow.runtime.user_context import set_current_user
    from deerflow.sp.runtime import make_sp_agent

    set_current_user(SimpleNamespace(id="full-eval", role="admin"))
    query = json.loads((directory / "query.json").read_text())
    request_message = HumanMessage(content=query["prompt"], additional_kwargs={"report_length": query["report_length"]} if query.get("report_length") is not None else {})
    thread = f"full-{query['id']}"
    app = get_app_config()
    runtime = dict(
        thread_id=thread,
        run_id=f"{thread}-{uuid4().hex[:12]}",
        user_id="full-eval",
        model_name=app.models[0].name,
        thinking_enabled=bool(app.models[0].supports_thinking),
        sp_subagent_thinking_enabled=bool(app.models[0].supports_thinking),
        debug_trace_enabled=True,
        max_concurrent_subagents=6,
        sp_subagent_timeout_seconds=timeout - 30,
        sp_central_timeout_seconds=90,
        sp_central_retry_timeout_seconds=60,
    )
    graph_config = {"configurable": runtime, "context": runtime, "metadata": {"experiment": "full-report-smoke", "debug_trace_enabled": True}, "recursion_limit": 1600}
    event_timeout = no_progress_timeout or (300 if profile == "deepseek" else 1800)
    dump(directory / "run-config.json", graph_config)
    last = {}
    error = None
    started = time.time()
    events = 0

    async def run():
        nonlocal last, error, events
        async with AsyncSqliteSaver.from_conn_string(str(directory / "checkpoints.sqlite")) as checkpoint:
            graph = make_sp_agent(graph_config, app_config=app)
            graph.checkpointer = checkpoint
            try:
                async with asyncio.timeout(timeout):
                    iterator = graph.astream({"messages": [request_message]}, config=graph_config, context=runtime, stream_mode=["values", "custom"]).__aiter__()
                    while True:
                        try:
                            mode, data = await asyncio.wait_for(anext(iterator), timeout=event_timeout)
                        except StopAsyncIteration:
                            break
                        events += 1
                        if mode == "values":
                            last = data
                            dump(directory / "state.json", safe(last))
                        with (directory / "events.jsonl").open("a") as stream:
                            stream.write(json.dumps({"time": time.time(), "mode": mode, "data": safe(data)}, ensure_ascii=False) + "\n")
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"

    asyncio.run(run())
    outputs = get_paths().sandbox_outputs_dir(thread, user_id="full-eval")
    ledgers = list(outputs.glob("report/*/ledger.json"))
    ledger = json.loads(ledgers[-1].read_text()) if ledgers else {}
    dump(directory / "ledger.json", ledger)
    final = ledger.get("final_report") or {}
    content = Path(final["path"]).read_text() if final.get("path") and Path(final["path"]).exists() else ""
    if content:
        (directory / "final-report.md").write_text(content)
    tree = json.loads(Path(ledger["tree"]["path"]).read_text()) if ledger.get("tree") else {}
    writable = {n["node_id"] for n in tree.get("nodes", []) if n.get("kind") == "writable"}
    current = {d["node_id"] for d in ledger.get("drafts", []) if d.get("is_current")}
    dump(
        directory / "metrics.json",
        dict(
            id=query["id"],
            delivered=bool(ledger.get("delivered")),
            error=error,
            elapsed_seconds=round(time.time() - started, 1),
            events=events,
            writable_count=len(writable),
            current_drafts=len(current),
            missing_nodes=sorted(writable - current),
            final_chars=len(content),
            citation_sources=len(final.get("citation_numbering") or {}),
            final_hash_ok=bool(content) and hashlib.sha256(content.encode()).hexdigest() == final.get("sha256"),
            last_stage=last.get("sp_current_stage"),
            last_handler=safe(last.get("sp_last_handler_result")),
            **({"length": final.get("length"), "word_length_verified": False} if ledger.get("length_contract") else {}),
            overall_pass=bool(ledger.get("delivered")) and bool(content) and not error,
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ids", default="31,11,17", help="Comma-separated Chinese case IDs")
    parser.add_argument("--not-before", required=True)
    parser.add_argument("--timeout", type=int, default=1500)
    parser.add_argument("--no-progress-timeout", type=int, help="Seconds to allow between graph events")
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--start", action="store_true")
    parser.add_argument("--model-profile", choices=MODEL_PROFILES, default="deepseek")
    parser.add_argument("--config", type=Path, help="Base SP2 config, defaults to the repository config.yaml")
    parser.add_argument("--grammar-python", help="Python with xgrammar for Qwen A3B structured tools")
    parser.add_argument("--length-band", type=int, choices=(10000, 20000, 30000), help="Select the length contract, Outline budget and role guidance for the model profile")
    parser.add_argument("--word-length", nargs=3, type=int, metavar=("MIN", "TARGET", "MAX"), help="Opt-in whole-document estimated Word range; exact Word verification remains separate")
    parser.add_argument("--writer-target-percent", type=int, help="Experimental Writer generation target scale (1-100); requires --word-length and preserves final acceptance range")
    parser.add_argument("--paragraph-plan", action="store_true", help="Require Outline-authored paragraph plans and scope exclusions; requires --word-length")
    parser.add_argument("--compact-outline", action="store_true", help="First-pass scope selection with band-dependent guidance; requirements and evidence take priority over suggested counts; requires --word-length")
    parser.add_argument("--writer-task-cards", action="store_true", help="Require selected claims/facts and exact bounded source passages in Writer input; requires --compact-outline")
    parser.add_argument("--no-length-revision", action="store_true", help="Stop on a length-only failure without compression; native content review remains")
    parser.add_argument("--writer-submission-limit", action="store_true", help="Check chapter length before save; at most one complete resubmission; requires --word-length")
    parser.add_argument("--writer-submission-tolerance-percent", type=int, help="Chapter saving tolerance (0-5); requires --writer-submission-limit; whole-report range unchanged")
    args = parser.parse_args()
    if args.no_progress_timeout is not None and args.no_progress_timeout <= 0:
        parser.error("--no-progress-timeout must be positive")
    if args.grammar_python and args.model_profile != "qwen-a3b":
        parser.error("--grammar-python applies to qwen-a3b")
    grammar_python = args.grammar_python or (
        os.environ.get("QWEN3_A3B_GRAMMAR_PYTHON") if args.model_profile == "qwen-a3b" else None
    )
    config_source = (args.config or Path(os.environ.get("DEER_FLOW_CONFIG_PATH", ROOT / "config.yaml"))).resolve()
    band_contract = None
    selected_band = args.length_band
    model_profile = read_profile(args.model_profile)
    model_bands = model_profile.get("length_bands", {})
    if model_bands:
        selected_band = selected_band or model_profile["default_length_band"]
        if selected_band not in model_bands:
            supported = ", ".join(str(band) for band in sorted(model_bands))
            parser.error(f"{args.model_profile} has configured length bands: {supported}")
    if selected_band is not None and not args.worker:
        if any(
            (
                args.word_length is not None,
                args.writer_target_percent is not None,
                args.paragraph_plan,
                args.compact_outline,
                args.writer_task_cards,
                args.no_length_revision,
                args.writer_submission_limit,
                args.writer_submission_tolerance_percent is not None,
            )
        ):
            parser.error("--length-band cannot combine with manual length flags")
        from deerflow.sp.report.length import contract_for_band, normalize_contract

        band_contract = contract_for_band(selected_band)
        if model_bands:
            band_contract = normalize_contract({**band_contract, **model_bands[selected_band]})
    if args.writer_target_percent is not None and args.word_length is None:
        parser.error("--writer-target-percent requires --word-length")
    if args.paragraph_plan and args.word_length is None:
        parser.error("--paragraph-plan requires --word-length")
    if args.compact_outline and args.word_length is None:
        parser.error("--compact-outline requires --word-length")
    if args.writer_task_cards and not args.compact_outline:
        parser.error("--writer-task-cards requires --compact-outline")
    if args.no_length_revision and args.word_length is None:
        parser.error("--no-length-revision requires --word-length")
    if args.compact_outline and (args.paragraph_plan or args.writer_submission_limit):
        parser.error("--compact-outline cannot combine with --paragraph-plan or --writer-submission-limit")
    if args.writer_submission_limit and args.word_length is None:
        parser.error("--writer-submission-limit requires --word-length")
    if args.writer_submission_tolerance_percent is not None and not args.writer_submission_limit:
        parser.error("--writer-submission-tolerance-percent requires --writer-submission-limit")
    length_contract = band_contract
    if args.word_length is not None:
        from deerflow.sp.report.length import normalize_contract

        length_values = dict(zip(("min_words", "target_words", "max_words"), args.word_length, strict=True))
        if args.writer_target_percent is not None:
            length_values["writer_target_percent"] = args.writer_target_percent
        if args.paragraph_plan:
            length_values["paragraph_plan_required"] = True
        if args.compact_outline:
            length_values["compact_outline"] = True
        if args.writer_task_cards:
            length_values["writer_task_cards"] = True
        if args.no_length_revision:
            length_values["length_auto_revision"] = False
        if args.writer_submission_limit:
            length_values["writer_submission_limit"] = True
        if args.writer_submission_tolerance_percent is not None:
            length_values["writer_submission_tolerance_percent"] = args.writer_submission_tolerance_percent
        length_contract = normalize_contract(length_values)
    gate = datetime.fromisoformat(args.not_before).timestamp()
    out = args.output.resolve()
    if args.worker:
        worker(
            out, gate, args.timeout, profile=args.model_profile, config_source=config_source,
            grammar_python=grammar_python, no_progress_timeout=args.no_progress_timeout,
        )
        return
    if args.start and not config_source.is_file():
        parser.error(f"SP2 config not found: {config_source}")
    ids = [int(x) for x in args.ids.split(",")]
    queries = {q["id"]: q for q in map(json.loads, (ROOT / "query.jsonl").read_text().splitlines())}
    for i in ids:
        if i not in queries:
            parser.error(f"unknown case ID: {i}")
        if queries[i].get("language") != "zh":
            parser.error(f"case {i} is outside the Chinese report evaluation set")
    out.mkdir(parents=True, exist_ok=False)
    dump(
        out / "manifest.json",
        dict(
            ids=ids,
            not_before=args.not_before,
            concurrency=len(ids),
            timeout=args.timeout,
            no_progress_timeout=args.no_progress_timeout or (300 if args.model_profile == "deepseek" else 1800),
            model_profile=args.model_profile,
            scope="native make_sp_agent Central graph from original query; no stage replay; SQLite checkpoints; frontend excluded",
            status="waiting" if args.start else "prepared_only",
            **({"report_length": length_contract} if length_contract is not None else {}),
        ),
    )
    for i in ids:
        d = out / str(i)
        d.mkdir()
        dump(d / "query.json", {**queries[i], **({"report_length": length_contract} if length_contract is not None else {})})
        (d / "request.md").write_text(queries[i]["prompt"])
    hashes = {}
    for prefix in ("backend/packages/harness/deerflow", "backend/scripts", "skills/public"):
        for f in (ROOT / prefix).rglob("*"):
            if f.suffix in {".py", ".md", ".yaml"}:
                data = f.read_bytes()
                hashes[str(f.relative_to(ROOT))] = hashlib.sha256(data).hexdigest()
                target = out / "code" / f.relative_to(ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
    dump(out / "source-hashes.json", hashes)
    if not args.start:
        print("Prepared only: no models or paid APIs invoked.", flush=True)
        return
    while time.time() < gate:
        print(json.dumps({"status": "waiting_for_off_peak", "seconds": round(gate - time.time())}), flush=True)
        time.sleep(min(30, max(0, gate - time.time())))

    def run(i):
        d = out / str(i)
        command = [
            sys.executable, str(Path(__file__).resolve()), "--worker", "--output", str(d),
            "--not-before", args.not_before, "--timeout", str(args.timeout),
            "--model-profile", args.model_profile, "--config", str(config_source),
        ]
        if grammar_python:
            command.extend(["--grammar-python", grammar_python])
        if args.no_progress_timeout is not None:
            command.extend(["--no-progress-timeout", str(args.no_progress_timeout)])
        with (d / "worker.log").open("w") as log:
            result = run_worker_process(
                command,
                directory=d,
                log=log,
                timeout_seconds=args.timeout + 90,
                no_progress_seconds=args.no_progress_timeout or (300 if args.model_profile == "deepseek" else 1800),
            )
            dump(d / "process-result.json", result)
            if result["stop_reason"] or not (d / "metrics.json").exists():
                dump(d / "metrics.json", dict(id=i, overall_pass=False, delivered=False, error=result["stop_reason"] or f"worker_exit_{result['returncode']}", elapsed_seconds=result["elapsed_seconds"]))
        return json.loads((d / "metrics.json").read_text())

    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ids)) as pool:
        for future in concurrent.futures.as_completed([pool.submit(run, i) for i in ids]):
            row = future.result()
            rows.append(row)
            dump(out / "results.json", rows)
            lines = ["# Central 全链路 smoke", "", "| ID | 交付 | 草稿/节点 | 来源 | 结果 |", "|---|---|---|---|---|"]
            for r in rows:
                lines.append(f"| {r['id']} | {r.get('delivered')} | {r.get('current_drafts')}/{r.get('writable_count')} | {r.get('citation_sources')} | [详情]({r['id']}/metrics.json) |")
            (out / "REPORT.md").write_text("\n".join(lines) + "\n")
            print(json.dumps({k: v for k, v in row.items() if k != "last_handler"}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
