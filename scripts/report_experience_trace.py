"""Save observable report trial trace summaries without printing credentials."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("result_dir", type=Path)
    args = parser.parse_args()
    folder = args.result_dir
    request = json.loads((folder / "request.json").read_text())
    thread = request["thread_id"]
    credentials = json.loads((ROOT / "backend/.deer-flow/local-admin.json").read_text())
    with httpx.Client(base_url="http://127.0.0.1:8201", trust_env=False, timeout=30) as client:
        client.post("/api/v1/auth/login/local", data={"username": credentials["email"], "password": credentials["password"]}).raise_for_status()
        response = client.get(f"/api/threads/{thread}/runs")
        response.raise_for_status()
        run = response.json()[0]
        response = client.get(f'/api/threads/{thread}/runs/{run["run_id"]}/debug-trace')
        response.raise_for_status()
        trace = response.json()
    rows = []
    for step in trace["steps"]:
        row = {key: step.get(key) for key in ("seq", "actor", "parent_id", "kind", "label", "status", "duration_ms", "tokens")}
        if step.get("kind") in {"tool_result", "error"}:
            summary = step.get("summary", "")
            try:
                body = json.loads(summary)
            except (ValueError, TypeError):
                body = {}
            if isinstance(body, dict):
                row.update({key: body[key] for key in ("error", "detail", "validation_ok", "saved", "source_id", "material_id") if key in body})
            if step.get("kind") == "error":
                row["summary"] = summary
        rows.append(row)
    compact = {key: trace.get(key) for key in ("status", "event_count", "stop_reason", "stop_detail", "tokens")}
    compact["steps"] = rows
    (folder / "trace-summary.json").write_text(json.dumps(compact, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"thread_id": thread, "run_id": run["run_id"], "status": run["status"], "tokens": trace.get("tokens"), "last_steps": [{key: step.get(key) for key in ("seq", "actor", "kind", "label", "summary")} for step in trace["steps"][-5:]]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
