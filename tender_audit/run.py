"""Validate inputs offline or run isolated audits from the repository root."""

import argparse
import os
import time
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pydantic import TypeAdapter

from tender_audit.cases import AuditCase

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_ROOT = ROOT / ".deer-flow" / "tender-audit"


def load_cases(path: Path, case_id: int | None = None) -> list[AuditCase]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = TypeAdapter(list[AuditCase]).validate_python(
        [data] if isinstance(data, dict) else data
    )
    if not cases or len({case.case_id for case in cases}) != len(cases):
        raise ValueError("Expected at least one case and unique case_id values")
    if case_id is None:
        return cases
    for case in cases:
        if case.case_id == case_id:
            return [case]
    raise ValueError(f"Unknown case_id {case_id}")


def interrupted(target, case_id, code, elapsed):
    from tender_audit.worker import save
    from tender_audit.observability import AuditTrace

    trace = AuditTrace(target)
    for fname, records in [
        ("model_calls.jsonl", trace.model_records),
        ("tool_calls.jsonl", trace.tool_records),
    ]:
        path = target / fname
        if path.exists():
            with path.open() as stream:
                for line in stream:
                    try:
                        records.append(json.loads(line))
                    except ValueError:
                        break
    stage = target / "live-stage.json"
    metrics = trace.metrics(elapsed)
    metrics.update(
        case_id=case_id,
        status="failed",
        failure_code=code,
        failure_stage=json.loads(stage.read_text())["stage"]
        if stage.exists()
        else "startup",
        native_finish_observed=False,
        token_usage_complete=False,
        stop_reason=code,
        ragflow_calls=metrics["tools"]["ragflow_calls"],
        attempt_dir=str(target),
    )
    save(target / "metrics.json", metrics)
    save(target / "attempt-summary.json", metrics)
    return metrics


def run_case(case: AuditCase, directory: Path) -> dict:
    name = f"case_{case.case_id:02d}"
    source = directory / "inputs" / f"{name}.json"
    target = directory / name
    command = [
        sys.executable,
        "-B",
        "-m",
        "tender_audit.worker",
        "--input",
        str(source),
        "--output",
        str(target),
        "--enable-live-audit",
    ]
    failure = {"case_id": case.case_id, "status": "failed", "log": f"{name}.log"}
    start = time.monotonic()
    try:
        source.write_text(
            json.dumps(case.public_dict(), ensure_ascii=False), encoding="utf-8"
        )
        with (directory / f"{name}.log").open("w") as log:
            process = subprocess.run(
                command,
                cwd=ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=float(os.getenv("TENDER_AUDIT_RULE_TIMEOUT_SECONDS", "1800"))
                + 60,
            )
        summary = target / "attempt-summary.json"
        if not summary.is_file():
            return {
                **failure,
                **interrupted(
                    target, case.case_id, "WORKER_EXIT", time.monotonic() - start
                ),
                "exit_code": process.returncode,
            }
        row = json.loads(summary.read_text())
        if process.returncode and row["status"] == "completed":
            return {**failure, "exit_code": process.returncode}
        return row
    except subprocess.TimeoutExpired:
        return interrupted(
            target, case.case_id, "RULE_TIMEOUT", time.monotonic() - start
        )
    except (OSError, ValueError) as exc:
        return {**failure, "error": str(exc)}


def main(args=None):
    parser = argparse.ArgumentParser(description="招标文件审核")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--case-id", type=int)
    parser.add_argument(
        "--output", required=True, help="New batch name under .deer-flow/tender-audit"
    )
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument(
        "--enable-live-audit", action="store_true", help="Contact the model and RAGFlow"
    )
    options = parser.parse_args(args)
    if (
        options.concurrency < 1
        or not options.output.strip()
        or options.output in (".", "..")
        or Path(options.output).name != options.output
    ):
        parser.error(
            "Use positive concurrency and a single directory name for --output"
        )
    try:
        cases = load_cases(options.input, options.case_id)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if not options.enable_live_audit:
        print(f"Validated {len(cases)} case(s) offline")
        return 0
    directory = OUTPUT_ROOT / options.output
    try:
        directory.mkdir(parents=True, exist_ok=False)
        (directory / "inputs").mkdir()
    except OSError as exc:
        parser.error(str(exc))
    with ThreadPoolExecutor(max_workers=options.concurrency) as pool:
        rows = list(pool.map(lambda case: run_case(case, directory), cases))
    summary = directory / "summary.json"
    summary.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(summary)
    return int(any(row["status"] != "completed" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
