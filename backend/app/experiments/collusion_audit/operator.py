"""Portable operator workflow; each rule still executes the native SP graph."""

import argparse
import asyncio
import hashlib
import html
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
ROLES = {"tender", "bid", "quote_detail", "quote_opening", "public_template"}
DOCUMENT_FIELDS = {"id", "source", "role", "bidder", "round", "lot"}
SAFE_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\Z")


_worker_local = threading.local()


class WorkerControl:
    """A controller owns only the subprocesses started for this batch."""

    def __init__(self):
        self.lock = threading.Lock()
        self.children = set()
        self.stopped = threading.Event()

    def cancel(self):
        with self.lock:
            self.stopped.set()
            for process in self.children:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path, data):
    from .knowledge import atomic

    atomic(path, data)


def file_hash(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def stage_manifest(specification, workspace):
    """Copy only explicit PDF originals; never walk/admit a whole source folder."""
    from pypdf import PdfReader

    from .data import safe_document

    specification, workspace = Path(specification).resolve(), Path(workspace).resolve()
    value = read_json(specification)
    if workspace.exists():
        raise ValueError("Workspace already exists; prepare into a new directory")
    if set(value) - {"project_id", "project_name", "documents"}:
        raise ValueError("Only project identity and original document declarations are allowed")
    if not SAFE_ID.fullmatch(str(value.get("project_id", ""))) or not isinstance(value.get("project_name"), str) or not value["project_name"].strip():
        raise ValueError("A portable project_id and a human-readable project_name are required")
    if not isinstance(value.get("documents"), list) or not value["documents"]:
        raise ValueError("Declare each original PDF explicitly")
    documents, ids, assignments = [], set(), set()
    for raw in value["documents"]:
        if not isinstance(raw, dict) or set(raw) - DOCUMENT_FIELDS:
            raise ValueError("Unknown document field; historical analysis/notes are not admitted")
        if not SAFE_ID.fullmatch(str(raw.get("id", ""))) or raw["id"] in ids:
            raise ValueError("Invalid or duplicate document id")
        if raw.get("role") not in ROLES:
            raise ValueError("Only original tender/bid/quotation/public_template roles are allowed")
        if any(not isinstance(raw.get(k), str) or not raw[k].strip() for k in ("round", "lot")):
            raise ValueError("Each document must explicitly declare nonempty round and lot strings")
        if raw["role"] not in {"tender", "public_template"} and (not isinstance(raw.get("bidder"), str) or not raw["bidder"].strip()):
            raise ValueError("Bidder name required for bidding documents")
        source = Path(raw["source"]).expanduser()
        source = (specification.parent / source).resolve() if not source.is_absolute() else source.resolve()
        if source.suffix.lower() != ".pdf" or not source.is_file() or not safe_document(source):
            raise ValueError("Only original PDFs, outside historical-analysis/report paths, are accepted")
        if workspace == source.parent or workspace.is_relative_to(source.parent):
            raise ValueError("Choose a workspace separate from the original document directories")
        assignment = (str(source), raw["round"], raw["lot"])
        if assignment in assignments:
            raise ValueError("Same source is assigned more than once in the same round/lot")
        try:
            reader = PdfReader(source)
            if reader.is_encrypted or not len(reader.pages):
                raise ValueError("Encrypted/empty PDF")
            pages = len(reader.pages)
        except Exception as exc:
            raise ValueError("Unreadable original PDF: " + source.name) from exc
        doc = {k: raw[k] for k in ("id", "role", "round", "lot")}
        if raw.get("bidder"):
            doc["bidder"] = raw["bidder"]
        doc.update(path=str(Path("documents") / raw["id"] / source.name), expected_sha256=file_hash(source), original_pages=pages)
        documents.append((source, doc))
        ids.add(raw["id"])
        assignments.add(assignment)
    if not any(d["role"] == "bid" for _, d in documents):
        raise ValueError("At least one main bid PDF is required")
    workspace.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".collusion-prepare-", dir=workspace.parent))
    try:
        project = stage / "project_complete"
        project.mkdir()
        for source, doc in documents:
            dest = project / doc["path"]
            dest.parent.mkdir(parents=True)
            shutil.copy2(source, dest)
            if file_hash(dest) != doc["expected_sha256"]:
                raise ValueError("Original changed during staging")
        missing = sorted({(d["round"], d["lot"]) for _, d in documents if d["role"] == "bid"} - {(d["round"], d["lot"]) for _, d in documents if d["role"] in {"tender", "public_template"}})
        manifest = {
            "schema_version": "1.0",
            "project_id": value["project_id"],
            "project_name": value["project_name"],
            "data_root": ".",
            "documents": [d for _, d in documents],
            "parameters": {},
            "scope_note": "Only explicitly declared originals; no historical analysis or rule experience. Missing tender round/lot scopes: " + str(missing),
        }
        save_json(project / "manifest.json", manifest)
        shutil.copy2(ROOT / "collusion_audit/rules.json", stage / "rules.json")
        save_json(stage / "operator-inputs.json", value)  # Operator only; never mounted for agents.
        stage.rename(workspace)
        return manifest
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def check_workspace(workspace, *, require_knowledge=True):
    workspace = Path(workspace).resolve()
    project = workspace / "project_complete"
    m = read_json(project / "manifest.json")
    from .split_bids import validate_split_project

    validate_split_project(project)
    for doc in m["documents"]:
        p = (project / doc["path"]).resolve()
        if not p.is_relative_to(project) or not p.is_file() or file_hash(p) != doc["expected_sha256"]:
            raise ValueError("Original SHA256 changed or path escaped project: " + doc["id"])
    rules = read_json(workspace / "rules.json")
    if [r["合并规则ID"] for r in rules] != select_rules(None):
        raise ValueError("Expected the complete generic M01-M15 catalog")
    if require_knowledge:
        from .knowledge import KnowledgeStore

        index = workspace / "knowledge/mineru-v1/index.json"
        if not index.is_file() or set(read_json(index).get("documents", {})) != {d["id"] for d in m["documents"]}:
            raise ValueError("Knowledge index must cover every declared PDF, and no others")
        store = KnowledgeStore(index.parent)
        if set(store.index["documents"]) != {d["id"] for d in m["documents"]}:
            raise ValueError("Knowledge index must cover every declared PDF, and no others")
        for doc in m["documents"]:
            entry = store.document(doc["id"])
            if not entry.get("ready") or entry.get("source_sha256") != doc["expected_sha256"] or not store.rows(doc["id"]):
                raise ValueError("Knowledge parse missing or source hash changed: " + doc["id"])
    return {"project": m["project_name"], "documents": len(m["documents"]), "knowledge_checked": require_knowledge}


def select_rules(rules):
    all_rules = [f"M{i:02d}" for i in range(1, 16)]
    if rules is None:
        return all_rules
    if not rules or len(set(rules)) != len(rules) or any(r not in all_rules for r in rules):
        raise ValueError("Choose distinct rule IDs from M01-M15")
    return list(rules)


def worker_command(rule, attempt, workspace, config, env_file, timeout):
    workspace = Path(workspace).resolve()
    return [
        sys.executable,
        "-m",
        "app.experiments.collusion_audit.runner",
        "--rule",
        rule,
        "--worker-directory",
        str(attempt),
        "--project",
        str(workspace / "project_complete"),
        "--rules",
        str(workspace / "rules.json"),
        "--knowledge-root",
        str(workspace / "knowledge/mineru-v1"),
        "--config",
        str(config),
        "--env-file",
        str(env_file),
        "--ragflow-env-file",
        str(env_file),
        "--model",
        "qwen3-8-27b",
        "--timeout",
        str(timeout),
        "--rule-level-review",
        "--quality-controls",
        "--general-quality",
        "--report-format",
        "html",
        "--resilient-delivery",
        "--central-efficiency",
        "--reporter-delivery",
        "--evidence-role-capacity",
        "--evidence-max-tokens",
        "16384",
        "--evidence-request-timeout",
        "960",
        "--reporter-max-tokens",
        "32768",
        "--reporter-request-timeout",
        "3600",
        "--central-retry-timeout",
        "1200",
        "--central-retry-max-tokens",
        "8192",
        "--literal-report-edits",
        "--empty-memory-recall",
        "--all-no-thinking",
        "--html-format-only",
    ]


def child_environment(config, env_file):
    from dotenv import dotenv_values

    values = {k: v for k, v in dotenv_values(env_file).items() if v is not None}
    if not values.get("DCC_MODEL_BASE_URL", os.getenv("DCC_MODEL_BASE_URL")) or not values.get("DCC_MODEL_API_KEY", os.getenv("DCC_MODEL_API_KEY")):
        raise ValueError("Fill DCC_MODEL_BASE_URL and DCC_MODEL_API_KEY in the chosen env file")
    env = {
        **os.environ,
        **values,
        "COLLUSION_CONFIG": str(config),
        "DEER_FLOW_CONFIG_PATH": str(config),
        "COLLUSION_RAGFLOW_ENV_FILE": str(env_file),
        "DEER_FLOW_PROJECT_ROOT": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join([str(ROOT / "backend"), str(ROOT / "backend/packages/harness"), str(ROOT / "vendor/bid_audit_tools")]),
    }
    # This entry point always enables structured sources and rule-level delivery.
    env.setdefault("COLLUSION_TEXT_FOCUS", "1")
    if env["COLLUSION_TEXT_FOCUS"] not in {"0", "1"}:
        raise ValueError("COLLUSION_TEXT_FOCUS must be 0 or 1")
    for k in ("NO_PROXY", "no_proxy"):
        env[k] = ",".join(filter(None, [env.get(k, ""), "127.0.0.1", "localhost"]))
    return env


async def _probe(directory):
    from langchain_core.messages import HumanMessage, ToolMessage
    from langchain_core.tools import StructuredTool

    from app.experiments.tender_audit.observability import AuditTrace
    from app.experiments.tender_audit.runner import experiment_config
    from deerflow.models import create_chat_model

    from .fast_delivery import disable_model_thinking

    config = experiment_config("qwen3-8-27b", max_tokens=1024)
    disable_model_thinking(config)
    trace = AuditTrace(directory, secrets=(str(config.models[0].model_extra.get("api_key", "")),))
    model = create_chat_model(name="qwen3-8-27b", thinking_enabled=False, app_config=config, attach_tracing=False, max_tokens=1024)
    start = time.monotonic()
    try:
        plain = await asyncio.wait_for(model.ainvoke([HumanMessage(content="连通性测试，只回复OK。")], config={"callbacks": [trace]}), 300)
        if not plain.content:
            raise ValueError("Empty model content")

        def echo(value: str) -> str:
            """Echo value unchanged for a connectivity check."""
            return value

        tool = StructuredTool.from_function(echo, name="collusion_probe")
        client = model.bind_tools([tool])
        prompt = [HumanMessage(content="请调用collusion_probe工具，value填ok。")]
        call = await asyncio.wait_for(client.ainvoke(prompt, config={"callbacks": [trace]}), 300)
        if not call.tool_calls or call.tool_calls[0]["name"] != "collusion_probe":
            raise ValueError("No native tool call returned")
        reply = ToolMessage(content="ok", tool_call_id=call.tool_calls[0]["id"])
        follow = await asyncio.wait_for(client.ainvoke([*prompt, call, reply], config={"callbacks": [trace]}), 300)
        if not follow.content:
            raise ValueError("Empty native tool-roundtrip response")
        result = {"passed": True, "thinking_enabled": False, "metrics": trace.metrics(time.monotonic() - start)}
    except Exception as exc:
        result = {"passed": False, "error": trace.safe(type(exc).__name__ + ": " + str(exc)), "metrics": trace.metrics(time.monotonic() - start)}
    save_json(directory / "preflight.json", result)
    return result


def probe_model(config, env_file, directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    command = [sys.executable, "-m", "app.experiments.collusion_audit.operator", "_probe", "--directory", str(directory), "--env-file", str(env_file)]
    with (directory / "worker.log").open("w") as log:
        p = subprocess.run(command, cwd=ROOT / "backend", env=child_environment(config, env_file), stdout=log, stderr=subprocess.STDOUT, timeout=1000)
    result = read_json(directory / "preflight.json") if (directory / "preflight.json").exists() else {"passed": False, "error": "Model probe exited before recording a result"}
    if p.returncode:
        result["passed"] = False
    return result


def execute_worker(command, attempt, timeout, env):
    """Host rule concurrency only; no hook chooses any internal role or step."""
    with (attempt.parent / (attempt.name + ".log")).open("w") as log:
        control = getattr(_worker_local, "control", None)
        if control:
            with control.lock:
                if control.stopped.is_set():
                    raise InterruptedError("Batch cancelled before worker submission")
                process = subprocess.Popen(command, cwd=ROOT / "backend", env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                control.children.add(process)
        else:
            process = subprocess.Popen(command, cwd=ROOT / "backend", env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            deadline = time.monotonic() + timeout + 120
            while True:
                if control and control.stopped.is_set():
                    raise InterruptedError("Operator cancelled this batch")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout + 120)
                try:
                    return process.wait(timeout=min(1, remaining))
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            raise
        finally:
            if control:
                with control.lock:
                    control.children.discard(process)


def source_identity(workspace, config, env_file):
    files = []
    for parent in [
        ROOT / "backend/app/experiments/collusion_audit",
        ROOT / "backend/app/experiments/tender_audit",
        ROOT / "backend/packages/harness/deerflow",
        ROOT / "vendor/bid_audit_tools/bid_audit",
        ROOT / "skills/public/collusion-reporting-html",
        ROOT / "skills/public/stackplanner-reporting",
    ]:
        files += [p for p in parent.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"]
    files += [ROOT / "backend/uv.lock", Path(config), Path(env_file), Path(workspace) / "rules.json", Path(workspace) / "project_complete/manifest.json", Path(workspace) / "knowledge/mineru-v1/index.json"]
    project = Path(workspace) / "project_complete"
    if read_json(project / "manifest.json").get("preprocessing"):
        files += [project / "originals-manifest.json", *sorted((project / "page_maps").glob("*.json"))]
    return {str(p.relative_to(ROOT) if p.is_relative_to(ROOT) else p): file_hash(p) for p in files if p.is_file()}


def _totals(records):
    fields = ("calls", "input_tokens", "output_tokens", "total_tokens")
    return {
        **{k: sum(x.get("llm_totals", {}).get(k, 0) or 0 for x in records) for k in fields},
        "duration_seconds_sum": sum(x.get("duration_seconds", 0) or 0 for x in records),
        "token_usage_complete": bool(records) and all(x.get("token_usage_complete", False) for x in records),
    }


def valid_delivery(record):
    if not (record.get("status") == "completed" and record.get("native_finish") and record.get("report_valid")):
        return False
    path = Path(record.get("attempt_directory", "")) / "report.html"
    return path.is_file() and (not record.get("report_sha256") or file_hash(path) == record["report_sha256"])


def publish_results(batch, rules, results, elapsed):
    selected, all_attempts, rows = [], [], []
    report_dir = batch / "reports"
    report_dir.mkdir(exist_ok=True)
    for rule in rules:
        for path in sorted((batch / rule).glob("attempt_*/metrics.json")):
            all_attempts.append(read_json(path))
        record = results.get(rule)
        dest = report_dir / (rule + ".html")
        if record and record.get("native_finish") and record.get("report_valid") and record.get("status") == "completed":
            source = Path(record["attempt_directory"]) / "report.html"
            if source.is_file() and (not record.get("report_sha256") or file_hash(source) == record["report_sha256"]):
                shutil.copy2(source, dest)
                record = {**record, "report": str(dest.relative_to(batch)), "report_sha256": file_hash(dest)}
                selected.append(record)
        detail = "运行中或等待派发" if not record else html.escape(str(record.get("failure_reason") or "未成功交付，请查看本次轨迹和错误"))
        rows.append("<tr><td>" + html.escape(rule) + "</td><td>" + (f'<a href="reports/{rule}.html">打开HTML报告</a>' if record in selected else detail) + "</td></tr>")
    manifest = {
        "results": selected,
        "all_attempts_cost": _totals(all_attempts),
        "selected_attempts_cost": _totals(selected),
        "wall_clock_seconds": elapsed,
        "cost_note": "Invocation totals include failed recorded attempts; preflight is separate. Unknown tokens are not zero actual usage; no currency estimate without provider prices.",
        "preflight": "preflight",
        "source_freeze": "source-freeze.json",
    }
    save_json(batch / "manifest.json", manifest)
    save_json(batch / "results.json", results)
    (batch / "index.html").write_text(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>逐规则审核报告</title>'
        "<style>body{max-width:1000px;margin:40px auto;padding:20px;font:16px/1.7 sans-serif}"
        "table{border-collapse:collapse;width:100%}td,th{padding:10px;border:1px solid #ccc}</style>"
        "<h1>逐规则审核报告</h1><p>原生智能体生成；运行完成不代表所有风险判断正确，仍需人工结合证据复核。</p>"
        "<table><tr><th>规则</th><th>结果</th></tr>" + "".join(rows) + '</table><p><a href="manifest.json">完整轨迹路径及开销</a> · <a href="status.json">运行状态</a></p></html>',
        encoding="utf-8",
    )
    return manifest


def run_batch(workspace, config, env_file, *, batch_name, rules=None, concurrency=6, timeout=14400, resume=False):
    import fcntl

    workspace, config, env_file = Path(workspace).resolve(), Path(config).resolve(), Path(env_file).resolve()
    rules = select_rules(rules)
    if not SAFE_ID.fullmatch(batch_name) or type(concurrency) is not int or not 1 <= concurrency <= 32 or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Portable batch name, concurrency 1..32 and a positive finite timeout required")
    check_workspace(workspace)
    env = child_environment(config, env_file)
    env["COLLUSION_OPERATOR_WORKSPACE"] = str(workspace)
    batch = workspace / "runs" / batch_name
    batch.parent.mkdir(parents=True, exist_ok=True)
    lock = (batch.parent / ("." + batch_name + ".lock")).open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        exists = batch.exists()
        if exists and not resume:
            raise ValueError("Batch exists; use a new name or explicit --resume")
        if resume and not exists:
            raise ValueError("Resume requires an existing batch")
        identity = source_identity(workspace, config, env_file)
        plan = {"rules": rules, "concurrency": concurrency, "timeout": timeout, "workspace": str(workspace), "config": str(config), "env_file": str(env_file), "native_scheduling": True, "all_no_thinking": True, "json_repair": False}
        plan["text_focus_requested"] = env["COLLUSION_TEXT_FOCUS"] == "1"
        if exists:
            old = read_json(batch / "plan.json")
            if old != plan or read_json(batch / "source-freeze.json") != identity:
                raise ValueError("Resume inputs/source/settings changed; use a new batch")
        else:
            batch.mkdir()
            save_json(batch / "plan.json", plan)
            save_json(batch / "source-freeze.json", identity)
        probe_path = batch / "preflight/preflight.json"
        checked = read_json(probe_path) if probe_path.is_file() else {}
        if not checked.get("passed"):
            checked = probe_model(config, env_file, batch / ("preflight" if not (batch / "preflight").exists() else "preflight-resume-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")))
        if not checked.get("passed"):
            status = {"phase": "blocked_model_preflight", "completed_rules": [], "failed_rules": [], "submitted": 0}
            save_json(batch / "status.json", status)
            return status
        results = read_json(batch / "results.json") if (batch / "results.json").is_file() else {}
        pending = []
        for rule in rules:
            previous = results.get(rule, {})
            if valid_delivery(previous):
                continue
            parent = batch / rule
            parent.mkdir(exist_ok=True)
            numbers = [int(p.name.split("_")[1]) for p in parent.glob("attempt_[0-9]*") if p.is_dir()]
            pending.append((rule, parent / f"attempt_{max(numbers, default=0) + 1:03d}"))
        started = time.monotonic()
        control = WorkerControl()

        def job(rule, attempt):
            _worker_local.control = control
            start = time.monotonic()
            try:
                code = execute_worker(worker_command(rule, attempt, workspace, config, env_file, timeout), attempt, timeout, env)
                record = (
                    read_json(attempt / "metrics.json")
                    if (attempt / "metrics.json").is_file()
                    else {
                        "rule_id": rule,
                        "status": "failed",
                        "native_finish": False,
                        "report_valid": False,
                        "error": "Worker exited before final metrics",
                        "returncode": code,
                        "duration_seconds": time.monotonic() - start,
                        "token_usage_complete": False,
                    }
                )
            except Exception as exc:
                record = {"rule_id": rule, "status": "failed", "native_finish": False, "report_valid": False, "error": type(exc).__name__, "duration_seconds": time.monotonic() - start, "token_usage_complete": False}
            if not (attempt / "metrics.json").exists():
                # Keep failed worker call costs even if the graph cannot finish.
                from app.experiments.tender_audit.observability import AuditTrace

                trace = AuditTrace(attempt)
                for path, target in [(attempt / "model_calls.jsonl", trace.model_records), (attempt / "tool_calls.jsonl", trace.tool_records)]:
                    if path.exists():
                        for line in path.read_text().splitlines():
                            try:
                                target.append(json.loads(line))
                            except json.JSONDecodeError:
                                pass
                record = {**trace.metrics(time.monotonic() - start), **record}
                from .failures import diagnose

                record.update(diagnose(record, {}))
                save_json(attempt / "metrics.json", record)
            record = {**record, "attempt_directory": str(attempt)}
            if record.get("status") == "completed" and not valid_delivery(record):
                record = {**record, "status": "failed", "delivery_error": "Native finish, validated real HTML and its hash are required"}
            if record.get("status") == "failed" and not record.get("failure_code"):
                from .failures import diagnose

                record.update(diagnose(record, {}))
            return record

        status = {}

        def checkpoint(active):
            nonlocal status
            status = {
                "phase": "cancelled" if control.stopped.is_set() else "running" if active else "finished",
                "planned_rules": rules,
                "completed_rules": [r for r in rules if results.get(r, {}).get("status") == "completed" and results[r].get("native_finish") and results[r].get("report_valid")],
                "failed_rules": [r for r in rules if r in results and results[r].get("status") != "completed"],
                "failure_reasons": {r: results[r].get("failure_reason") for r in rules if r in results and results[r].get("status") == "failed"},
                "active_rules": active,
                "concurrency": concurrency,
                "elapsed_seconds_this_session": time.monotonic() - started,
            }
            save_json(batch / "status.json", status)
            publish_results(batch, rules, results, time.monotonic() - started)

        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = {pool.submit(job, *item): item[0] for item in pending}
            checkpoint(list(futures.values()))
            try:
                for future in as_completed(futures):
                    rule = futures[future]
                    results[rule] = future.result()
                    checkpoint([r for f, r in futures.items() if not f.done()])
                    print(json.dumps({"rule": rule, "status": results[rule]["status"], "minutes": round(results[rule].get("duration_seconds", 0) / 60, 2)}, ensure_ascii=False), flush=True)
            except KeyboardInterrupt:
                control.cancel()
                for future in futures:
                    future.cancel()
                for future, rule in futures.items():
                    if not future.cancelled():
                        results[rule] = future.result()
                checkpoint([])
        checkpoint([])
        return status
    finally:
        lock.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("prepare", help="Explicit whitelist manifest → independent staged project")
    p.add_argument("--inputs", type=Path, required=True)
    p.add_argument("--workspace", type=Path, required=True)
    for name in ("check", "ingest", "run"):
        p = commands.add_parser(name)
        p.add_argument("--workspace", type=Path, required=True)
        if name == "check":
            p.add_argument("--originals-only", action="store_true")
        if name in {"ingest", "run"}:
            p.add_argument("--env-file", type=Path, required=True)
        if name == "ingest":
            p.add_argument("--workers", type=int, default=3)
        if name == "run":
            p.add_argument("--config", type=Path, required=True)
            p.add_argument("--batch-name", default="audit-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"))
            p.add_argument("--rules", nargs="+")
            p.add_argument("--concurrency", type=int, default=6)
            p.add_argument("--timeout", type=float, default=14400)
            p.add_argument("--resume", action="store_true")
    p = commands.add_parser("_probe", help=argparse.SUPPRESS)
    p.add_argument("--directory", type=Path, required=True)
    p.add_argument("--env-file", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        m = stage_manifest(args.inputs, args.workspace)
        result = {"documents": len(m["documents"]), "project": m["project_name"], "workspace": str(args.workspace.resolve())}
    elif args.command == "check":
        result = check_workspace(args.workspace, require_knowledge=not args.originals_only)
    elif args.command == "ingest":
        from dotenv import load_dotenv

        from .ingest import build

        load_dotenv(args.env_file.resolve(), override=True)
        check_workspace(args.workspace, require_knowledge=False)
        if not 1 <= args.workers <= 16:
            raise ValueError("Choose 1..16 parsing submission workers")
        result = build(args.workspace.resolve() / "project_complete", args.workspace.resolve() / "knowledge/mineru-v1", workers=args.workers, env_file=args.env_file.resolve())
        result = {"ready": result["ready"], "documents": len(result["documents"])}
    elif args.command == "_probe":
        from .runner import setup_env

        setup_env(args.directory, args.env_file)
        result = asyncio.run(_probe(args.directory))
    else:
        result = run_batch(args.workspace, args.config, args.env_file, batch_name=args.batch_name, rules=args.rules, concurrency=args.concurrency, timeout=args.timeout, resume=args.resume)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 130 if result.get("phase") == "cancelled" else 1 if result.get("passed") is False or result.get("failed_rules") or result.get("phase") == "blocked_model_preflight" else 0


if __name__ == "__main__":
    raise SystemExit(main())
