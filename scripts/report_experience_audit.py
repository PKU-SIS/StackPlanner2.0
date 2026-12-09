"""Audit one isolated follow-up against its imported accepted version."""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/packages/harness"))

from deerflow.sp.report import store as native  # noqa: E402
from deerflow.sp.report.ledger import ReportLedger  # noqa: E402
from deerflow.sp.report.turns.store import ReportTurnStore  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("result_dir", type=Path)
    args = parser.parse_args()
    result_dir = args.result_dir.resolve()
    request = json.loads((result_dir / "request.json").read_text())
    result = json.loads((result_dir / "result.json").read_text())
    thread_id = request["thread_id"]
    outputs = next(
        (ROOT / "backend/.deer-flow/users").glob(
            f"*/threads/{thread_id}/user-data/outputs"
        )
    )
    store = ReportTurnStore(
        outputs, user_id=outputs.parents[3].name, thread_id=thread_id
    )
    after_id = f"t{request['through'] + 1:04d}"
    after = store.inspect(after_id) if result["after_status"] == "accepted" else None
    before_id = (after or {}).get("base_version_id") or f"t{request['through']:04d}"
    before = store.inspect(before_id)
    before_ledger = ReportLedger.load(native.ReportPaths(outputs, before["report_id"]))
    before_drafts = {
        d["node_id"]: d["sha256"]
        for d in before_ledger.payload.get("drafts", [])
        if d.get("is_current")
    }
    audit = {
        "thread_id": thread_id,
        "compared_base_version_id": before_id,
        "before_verified": bool(store.verify(before_id)),
        "after_verified": bool(store.verify(after_id)) if after else False,
        "before_delivery_sha256": before["delivery"]["sha256"],
        "after_delivery_sha256": after["delivery"]["sha256"] if after else None,
        "head": store.index()["head"],
        "new_sources": [],
        "changed_canonical_nodes": [],
        "adjacent_duplicate_citations": [],
    }
    if after:
        after_ledger = ReportLedger.load(
            native.ReportPaths(outputs, after["report_id"])
        )
        after_drafts = {
            d["node_id"]: d["sha256"]
            for d in after_ledger.payload.get("drafts", [])
            if d.get("is_current")
        }
        audit["changed_canonical_nodes"] = sorted(
            node
            for node in before_drafts.keys() | after_drafts.keys()
            if before_drafts.get(node) != after_drafts.get(node)
        )
        old_sources = {s["source_id"] for s in before_ledger.payload.get("sources", [])}
        audit["new_sources"] = [
            {k: s.get(k) for k in ("source_id", "url", "title")}
            for s in after_ledger.payload.get("sources", [])
            if s["source_id"] not in old_sources
        ]
        old_path = outputs / before["delivery"]["final_path"].removeprefix(
            "/mnt/user-data/outputs/"
        )
        new_path = outputs / after["delivery"]["final_path"].removeprefix(
            "/mnt/user-data/outputs/"
        )
        old_text, new_text = old_path.read_text(), new_path.read_text()
        (result_dir / "body.patch").write_text(
            "".join(
                difflib.unified_diff(
                    old_text.splitlines(keepends=True),
                    new_text.splitlines(keepends=True),
                )
            )
        )
        audit["adjacent_duplicate_citations"] = sorted(
            set(re.findall(r"(\[\d+\])\1", new_text))
        )
    (result_dir / "audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(audit, ensure_ascii=False))


if __name__ == "__main__":
    main()
