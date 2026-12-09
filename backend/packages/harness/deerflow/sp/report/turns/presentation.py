"""Read-only dialogue projection. No lazy freezing, activation or publication."""

import difflib
import hashlib
import re
from collections.abc import Mapping
from pathlib import Path

from deerflow.sp.report import store as native
from deerflow.sp.report.ledger import ReportValidationError
from deerflow.sp.report.turns.adapter import opted_request
from deerflow.sp.report.turns.store import ReportTurnStore


def report_version_diff(state, *, user_id, thread_id, version_id):
    """Compare one accepted final Markdown with its recorded accepted base."""
    if not isinstance(state, Mapping) or not state.get("thread_data"):
        raise ReportValidationError("report dialogue unavailable")
    outputs = native.outputs_path_from_state(state)
    store = ReportTurnStore(outputs, user_id=user_id, thread_id=thread_id)
    index = store.index()
    if not re.fullmatch(r"t[0-9]{4,}", version_id) or version_id not in index["versions"]:
        raise ReportValidationError("accepted report version unavailable")
    base_id = index["versions"][version_id].get("base_version_id")
    if base_id not in index["versions"]:
        raise ReportValidationError("report version has no accepted base version")

    def final_text(version_id):
        store.verify(version_id)
        ref = index["versions"][version_id]
        ledger = store._accepted(store._paths(ref["report_id"]))
        final = ledger.payload["final_report"]
        path = Path(final["path"])
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != final["sha256"]:
            raise ReportValidationError("final report checksum mismatch")
        if len(data) > 2_000_000:
            raise ReportValidationError("report is too large to compare")
        return data.decode("utf-8"), final["sha256"]

    base_text, base_sha = final_text(base_id)
    current_text, current_sha = final_text(version_id)
    lines = list(
        difflib.unified_diff(
            base_text.splitlines(),
            current_text.splitlines(),
            fromfile=base_id,
            tofile=version_id,
            n=3,
            lineterm="",
        )
    )
    return {
        "base_version_id": base_id,
        "version_id": version_id,
        "base_sha256": base_sha,
        "sha256": current_sha,
        "lines": lines,
        "added_lines": sum(line.startswith("+") and not line.startswith("+++") for line in lines),
        "removed_lines": sum(line.startswith("-") and not line.startswith("---") for line in lines),
    }


def _section_changes(current, base):
    """Summarize accepted node changes; file copies are not text edits."""
    current_tree = native.read_json(Path(current.payload["tree"]["path"]))
    base_tree = native.read_json(Path(base.payload["tree"]["path"]))
    current_nodes = {node["node_id"]: node for node in current_tree["nodes"]}
    base_nodes = {node["node_id"]: node for node in base_tree["nodes"]}
    current_drafts = {draft["node_id"]: draft["sha256"] for draft in current.payload["drafts"] if draft.get("is_current")}
    base_drafts = {draft["node_id"]: draft["sha256"] for draft in base.payload["drafts"] if draft.get("is_current")}
    changes = []
    for node_id, node in current_nodes.items():
        previous = base_nodes.get(node_id)
        if previous is None:
            changes.append({"kind": "added", "title": node["title"]})
        elif node["title"] != previous["title"] or current_drafts.get(node_id) != base_drafts.get(node_id):
            changes.append({"kind": "changed", "title": node["title"]})
    for node_id, node in base_nodes.items():
        if node_id not in current_nodes:
            changes.append({"kind": "removed", "title": node["title"]})
    return sorted(changes, key=lambda change: {"added": 0, "removed": 1, "changed": 2}[change["kind"]])


def dialogue_view(state, *, user_id, thread_id):
    """Expose program-recorded turn outcomes separately from native report status.

    The caller must authorize thread ownership before supplying checkpoint state.
    This is a metadata projection, not a new integrity/factual acceptance check.
    """
    empty = {"available": False, "binding": None, "head_version_id": None, "active_version_id": None, "active_final_path": None, "active_changes": [], "versions": [], "current_turn": None}
    if not isinstance(state, Mapping) or not state.get("thread_data"):
        return empty
    outputs = native.outputs_path_from_state(state)
    store = ReportTurnStore(outputs, user_id=user_id, thread_id=thread_id)
    index = store.index()  # Enforces owner even if current native pointer is disabled.
    if not index["head"]:
        context = native.load_report_context(state)
        if context.status == "error":
            raise ReportValidationError("report context unavailable")
        if context.status != "delivered":
            return empty
        ledger = store._accepted(store._paths(context.report_id))
        return {**empty, "available": True, "binding": {"enabled": True, "report_id": context.report_id}, "active_final_path": ledger.payload["final_report"]["virtual_path"]}

    active = index.get("active_version") or index["head"]
    if active not in index["versions"] or index["head"] not in index["versions"]:
        raise ReportValidationError("invalid accepted version reference")
    versions = []
    for version_id, ref in index["versions"].items():
        turn = store.inspect(version_id)
        if turn["status"] != "accepted":
            raise ReportValidationError("version is not accepted")
        versions.append({"version_id": version_id, "report_id": ref["report_id"], "base_version_id": ref.get("base_version_id"), "message_id": turn["message_id"], "is_head": version_id == index["head"], "is_active": version_id == active})

    current = None
    request = opted_request(state)
    if request is not None:
        message, binding = request
        if binding["report_id"] in {ref["report_id"] for ref in index["versions"].values()}:
            from deerflow.sp.report.hooks import _message_id

            turn_id = index["requests"].get(_message_id(message))
            if turn_id:
                turn = store.inspect(turn_id)
                # Deliberately whitelist fields: diagnostics, raw queries and host
                # paths are not part of a public status response.
                current = {key: turn.get(key) for key in ("turn_id", "message_id", "status", "mode", "report_id", "base_version_id")}
                current["native_delivery_created"] = turn["status"] == "accepted" and turn["mode"] != "origin"
                current["response_only"] = bool(turn.get("response_only"))
    active_report_id = index["versions"][active]["report_id"]
    active_ledger = store._accepted(store._paths(active_report_id))
    base_id = index["versions"][active].get("base_version_id")
    base_ledger = store._accepted(store._paths(index["versions"][base_id]["report_id"])) if base_id in index["versions"] else None
    return {
        **empty,
        "available": True,
        "binding": {"enabled": True, "report_id": active_report_id},
        "head_version_id": index["head"],
        "active_version_id": active,
        "active_final_path": active_ledger.payload["final_report"]["virtual_path"],
        "active_changes": _section_changes(active_ledger, base_ledger) if base_ledger is not None else [],
        "versions": versions,
        "current_turn": current,
    }
