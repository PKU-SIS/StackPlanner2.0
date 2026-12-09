"""Run one fresh report request in a new local Gateway thread."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/packages/harness"))
from deerflow.sp.report import store as native  # noqa: E402
from deerflow.sp.report.assembly import final_binding_error  # noqa: E402
from deerflow.sp.report.ledger import ReportLedger  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--query-file", required=True, type=Path)
    parser.add_argument("--result-dir", required=True, type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--recursion-limit", type=int)
    args = parser.parse_args()
    folder = args.result_dir.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    query = args.query_file.read_text().strip()
    credentials = json.loads((ROOT / "backend/.deer-flow/local-admin.json").read_text())
    thread = f"report-robustness-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8]}"
    start = datetime.now(timezone.utc)
    (folder / "request.json").write_text(json.dumps({"thread_id": thread, "query": query, "model": args.model, "started": start.isoformat(), "recursion_limit": args.recursion_limit}, ensure_ascii=False, indent=2) + "\n")
    with httpx.Client(base_url="http://127.0.0.1:8201", trust_env=False, timeout=1800) as client:
        client.post("/api/v1/auth/login/local", data={"username": credentials["email"], "password": credentials["password"]}).raise_for_status()
        client.headers.update({"X-CSRF-Token": client.cookies["csrf_token"]})
        client.post("/api/threads", json={"thread_id": thread, "assistant_id": "stackplanner"}).raise_for_status()
        request = {
            "assistant_id": "stackplanner",
            "input": {"messages": [{"type": "human", "content": query, "id": f"robustness-{uuid4().hex}", "additional_kwargs": {}}]},
            "context": {"model_name": args.model, "debug_trace_enabled": True},
            "stream_mode": ["values", "custom"],
        }
        if args.recursion_limit:
            request["config"] = {"recursion_limit": args.recursion_limit}
        response = client.post(f"/api/threads/{thread}/runs/wait", json=request)
        if response.is_error:
            (folder / "gateway-error.json").write_text(response.text)
        response.raise_for_status()
        runs = client.get(f"/api/threads/{thread}/runs")
        runs.raise_for_status()
        rows = runs.json()
    finish = datetime.now(timezone.utc)
    outputs = next((ROOT / "backend/.deer-flow/users").glob(f"*/threads/{thread}/user-data/outputs"), None)
    delivered = False
    delivery_sha = None
    report_id = None
    if outputs:
        for ledger_path in sorted((outputs / "report").glob("*/ledger.json")):
            ledger = ReportLedger.load(native.ReportPaths(outputs, ledger_path.parent.name))
            record = ledger.payload.get("delivered") or {}
            if record.get("status") == "delivered" and final_binding_error(ledger) is None:
                final_path = outputs / record["final_path"].removeprefix("/mnt/user-data/outputs/")
                digest = hashlib.sha256(final_path.read_bytes()).hexdigest()
                if digest == record.get("sha256"):
                    delivered = True
                    report_id = ledger_path.parent.name
                    delivery_sha = digest
    result = {
        "thread_id": thread,
        "started": start.isoformat(),
        "finished": finish.isoformat(),
        "elapsed_seconds": round((finish - start).total_seconds(), 1),
        "native_delivered": delivered,
        "report_id": report_id,
        "delivery_sha256": delivery_sha,
        "runs": [{k: r.get(k) for k in ("run_id", "status", "total_tokens", "lead_agent_tokens", "subagent_tokens")} for r in rows],
    }
    (folder / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
