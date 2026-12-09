"""Run one isolated, verified report follow-up through the local Gateway.

This experiment helper reads local admin credentials without printing them. It
imports accepted native versions into a new thread, leaving the source intact.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "packages" / "harness"))
sys.path.insert(0, str(ROOT / "scripts"))

from deerflow.sp.report.turns.store import ReportTurnStore  # noqa: E402
from deerflow.sp.report.ledger import ReportValidationError  # noqa: E402
from report_pilot_entry import import_prefix  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-thread", required=True)
    parser.add_argument("--through", type=int, required=True)
    parser.add_argument("--query-file", type=Path, required=True)
    parser.add_argument("--result-dir", type=Path, required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()

    result_dir = args.result_dir.resolve()
    result_dir.mkdir(parents=True, exist_ok=False)
    credential = json.loads((ROOT / "backend/.deer-flow/local-admin.json").read_text())
    thread_id = f"report-hardfix-{datetime.now(timezone.utc):%Y%m%d}-{uuid4().hex[:8]}"
    query = args.query_file.read_text().strip()
    if not query:
        raise ValueError("empty query")

    with httpx.Client(
        base_url="http://127.0.0.1:8201", trust_env=False, timeout=1800
    ) as client:
        login = client.post(
            "/api/v1/auth/login/local",
            data={"username": credential["email"], "password": credential["password"]},
        )
        login.raise_for_status()
        client.headers.update({"X-CSRF-Token": client.cookies["csrf_token"]})
        created = client.post(
            "/api/threads",
            json={"thread_id": thread_id, "assistant_id": "stackplanner"},
        )
        created.raise_for_status()

        user_id = json.loads(
            (ROOT / "backend/.deer-flow/users")
            .glob(
                f"*/threads/{args.source_thread}/user-data/outputs/report_dialogue/index.json"
            )
            .__next__()
            .read_text()
        )["owner"]["user_id"]
        thread_root = ROOT / "backend/.deer-flow/users" / user_id / "threads"
        source = thread_root / args.source_thread / "user-data/outputs"
        target = ReportTurnStore(
            thread_root / thread_id / "user-data/outputs",
            user_id=user_id,
            thread_id=thread_id,
        )
        seed = import_prefix(
            source, target, result_dir / "prefix-provenance", through=args.through
        )
        before = target.inspect(f"t{args.through:04d}")
        request = {
            "assistant_id": "stackplanner",
            "input": {
                "messages": [
                    {
                        "type": "human",
                        "content": query,
                        "id": f"hardfix-{uuid4().hex}",
                        "additional_kwargs": {
                            "report_dialogue": {
                                "enabled": True,
                                "report_id": seed["report_id"],
                            }
                        },
                    }
                ]
            },
            "context": {"model_name": args.model, "debug_trace_enabled": True},
            "stream_mode": ["values", "custom"],
        }
        started = datetime.now(timezone.utc)
        (result_dir / "request.json").write_text(
            json.dumps(
                {
                    "thread_id": thread_id,
                    "source_thread": args.source_thread,
                    "through": args.through,
                    "query": query,
                    "model": args.model,
                    "started": started.isoformat(),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
        response = client.post(f"/api/threads/{thread_id}/runs/wait", json=request)
        if response.is_error:
            (result_dir / "gateway-error.json").write_text(response.text)
        response.raise_for_status()
        finished = datetime.now(timezone.utc)
        runs = client.get(f"/api/threads/{thread_id}/runs")
        runs.raise_for_status()
        try:
            after = target.inspect(f"t{args.through + 1:04d}")
        except ReportValidationError:
            after = None
        result = {
            "thread_id": thread_id,
            "started": started.isoformat(),
            "finished": finished.isoformat(),
            "elapsed_seconds": round((finished - started).total_seconds(), 1),
            "source_unchanged": seed["source_unchanged"],
            "before_status": before["status"],
            "after_status": after["status"] if after else "not_created",
            "before_report_id": before["report_id"],
            "after_report_id": after.get("report_id") if after else None,
            "head": target.index()["head"],
            "runs": [
                {
                    key: row.get(key)
                    for key in (
                        "run_id",
                        "status",
                        "total_tokens",
                        "lead_agent_tokens",
                        "subagent_tokens",
                    )
                }
                for row in runs.json()
            ],
        }
        (result_dir / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        )
        print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
