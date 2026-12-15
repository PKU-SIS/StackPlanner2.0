"""Report-mode orchestration hooks used by existing SP dispatch/acceptance paths.

This module is deliberately a thin host boundary: it reads the ledger, prepares
role input packets, validates Agent-declared structures, and records objective
attempts.  It does not decide evidence sufficiency or write report prose.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage

from deerflow.agents.thread_state import SP_CONCURRENT_MERGE_MODE_KEY
from deerflow.sp.actions.events import make_sp_event
from deerflow.sp.actions.handlers.base import HandlerContext
from deerflow.sp.actions.schema import ActionValidationError, HandlerResult, SPAction
from deerflow.sp.artifacts import SPArtifactAdapter
from deerflow.sp.memory import StackMemoryEntry
from deerflow.sp.report import assembly as report_assembly
from deerflow.sp.report import packets as report_packets
from deerflow.sp.report import store as report_store
from deerflow.sp.report import tree as report_tree
from deerflow.sp.report import writing as report_writing
from deerflow.sp.report.ledger import (
    ACTIVE_GAP_STATUSES,
    ReportLedger,
    ReportValidationError,
    gap_next_action,
    utc_now_iso,
)
from deerflow.sp.report.materials import _fetch_module as _tool_provider_module
from deerflow.sp.report.materials import build_fetch_material_tool, build_register_user_material_tool
from deerflow.sp.report.prompts import (
    REPORT_INTEGRATE_REVIEW_PROMPT,
    REPORT_OUTLINE_PROMPT,
    REPORT_RESEARCH_PROMPT,
    REPORT_WRITER_PROMPT,
)
from deerflow.sp.report.search_materials import build_search_material_tool
from deerflow.sp.report.tools import build_register_research_request_tool
from deerflow.sp.subagents import SPSubagentResult, SPSubagentTask
from deerflow.utils.messages import message_to_text

REPORT_DELEGATE_ROLES = frozenset({"outline", "researcher", "reporter", "writer"})
REPORT_READ_TOOLS = ("read_file", "grep", "glob", "ls")
REPORT_SUBAGENT_MAX_TURNS = 150
REPORT_CONTEXT_MESSAGE_NAME = "sp_report_context"
CONTEXT_INSTRUCTIONS = """
<report-control>
This is derived control state from the active report ledger, injected before
your model call. Do not edit the ledger by writing files. Use gap ids exactly.
Combine every selected `open` gap and its node-specific directions into one
Researcher delegation with all selected report_gap_ids. Share retrieval across
nodes instead of issuing one assignment per node. Wait until every selected
gap has returned one attempt (success, partial, timeout, or technical failure),
then call Outline once to judge all
`awaiting_outline` gaps together. Do not call Outline after each result. An
`open` gap that reappears after a technical failure is a returned observation,
not an automatic re-dispatch. A gap in `awaiting_outline`, `in_flight`, or
`awaiting_user` must not be dispatched. Do not ask Outline to judge only a
subset or skip awaiting gaps because output is long; use its configured
file-delivery tool. After an Outline result, inspect the returned tree version
and gap changes. Do not delegate integrate_review; the Harness fixed-acceptance
gate owns that review. The gate uses only ready/revise; local-edit re-review
loops are retired. sp_finish is allowed only for the current ready final and is
blocked by any unfinished research/write/feedback/gap/input state.

A write request marked `technical_failed` is unresolved work, never evidence
that the report is complete or merely waiting on a running Writer. Use the
ledger's `next_action` and exact failed node to ask Outline for a bounded
repair/new write request. If the failure cannot be repaired in this run, use
sp_ask_human to explain the failed section and request a decision. Never end
with a plain-text waiting message while a write request is `technical_failed`.
</report-control>
""".strip()


def report_context(state: Mapping[str, Any] | None) -> report_store.ReportContext:
    return report_store.load_report_context(state)


def report_mode_enabled(state: Mapping[str, Any] | None) -> bool:
    context = report_context(state)
    return context.is_active or context.status in {"error", "delivered", "abandoned"}


def active_report_required(state: Mapping[str, Any] | None) -> report_store.ReportContext:
    context = report_context(state)
    if context.status == "error":
        raise ReportValidationError(f"report ledger unavailable: {context.error}")
    if not context.is_active:
        raise ReportValidationError(f"report is not active (status={context.status})")
    return context


def ledger_for_state(state: Mapping[str, Any] | None) -> ReportLedger:
    return ReportLedger.load_for_context(active_report_required(state))


def _message_id(message: Any) -> str:
    explicit = getattr(message, "id", None)
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    text = message_to_text(message)
    return f"sha256:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:24]}"


def _visible_human_messages(state: Mapping[str, Any] | None) -> list[HumanMessage]:
    messages = state.get("messages") if isinstance(state, Mapping) else None
    if not isinstance(messages, list):
        return []
    result: list[HumanMessage] = []
    for message in messages:
        if not isinstance(message, HumanMessage):
            continue
        if getattr(message, "name", None) in {REPORT_CONTEXT_MESSAGE_NAME, "sp_task_memory_context"}:
            continue
        additional = getattr(message, "additional_kwargs", None)
        if isinstance(additional, Mapping) and additional.get("hide_from_ui") is True:
            continue
        if message_to_text(message).strip():
            result.append(message)
    return result


def sync_user_inputs(state: Mapping[str, Any] | None) -> None:
    """Persist visible human messages that are new to the active report."""
    context = report_context(state)
    if not context.is_active:
        return
    paths = _paths_for_context(context)
    with report_store.report_lock(paths):
        ledger = ReportLedger.load(paths)
        if ledger.payload.get("dialogue_turn"):
            return  # Complete derived input is bound by the turn adapter.
        changed = False
        for message in _visible_human_messages(state):
            text = message_to_text(message).strip()
            if not text:
                continue
            before = len(ledger.inputs())
            ledger.add_user_input(
                text,
                source="user_message",
                source_message_id=_message_id(message),
            )
            if len(ledger.inputs()) != before:
                changed = True
        if changed:
            ledger.save()


def _paths_for_context(context: report_store.ReportContext) -> report_store.ReportPaths:
    if context.outputs_path is None or not context.report_id:
        raise ReportValidationError(f"report context is not usable: {context.status}")
    return report_store.ReportPaths(context.outputs_path, context.report_id)


def _outline_delivery_path(paths: report_store.ReportPaths, action_id: str) -> Path:
    directory = paths.directory / "outline"
    return directory / f"delivery-{action_id}.json"


def _copy_rejected_outline_to_delivery(
    ledger: ReportLedger,
    action: SPAction,
    delivery_path: Path,
) -> bool:
    """Copy a validated rejected candidate to this delegation's fresh file.

    The candidate is intentionally not parsed: an incomplete JSON prefix is a
    valid recovery basis. Identity is checked through the ledger record, the
    actual outline-directory path, the recorded action id and the recorded text
    hash. A failed copy never leaves the final delivery path behind.
    """
    rejected = ledger.payload.get("rejected_outline")
    if not isinstance(rejected, Mapping):
        return False
    # ``kind`` is only an additional hint; identity, actual path ownership,
    # action id and content hash are the authoritative checks below.
    kind = rejected.get("kind")
    if kind is not None and str(kind) != "tree_candidate":
        return False
    raw_path = str(rejected.get("path") or "").strip()
    record_action_id = str(rejected.get("action_id") or "").strip()
    record_sha256 = str(rejected.get("sha256") or "").strip()
    if not raw_path or not record_action_id or not record_sha256:
        raise ReportValidationError("retained outline candidate is missing its recorded identity")
    outline_dir = (ledger.paths.directory / "outline").resolve()
    try:
        candidate_path = Path(raw_path).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ReportValidationError(f"retained outline candidate is unavailable: {exc}") from exc
    if not candidate_path.is_relative_to(outline_dir):
        raise ReportValidationError("retained outline candidate is outside the report outline directory")
    if candidate_path.name != f"rejected-{record_action_id}.json":
        raise ReportValidationError("retained outline candidate path does not match its recorded action id")
    if not candidate_path.is_file():
        raise ReportValidationError("retained outline candidate is not a regular file")
    try:
        text = report_store.read_text(candidate_path)
    except (OSError, UnicodeDecodeError) as exc:
        raise ReportValidationError(f"retained outline candidate is unreadable: {exc}") from exc
    if report_store.sha256_text(text) != record_sha256:
        raise ReportValidationError("retained outline candidate content does not match its recorded hash")
    recorded_chars = rejected.get("chars")
    if recorded_chars is not None:
        try:
            char_count = int(recorded_chars)
        except (TypeError, ValueError) as exc:
            raise ReportValidationError("retained outline candidate has an invalid recorded size") from exc
        if char_count != len(text):
            raise ReportValidationError("retained outline candidate size does not match its recorded size")
    if delivery_path.exists():
        raise ReportValidationError("current Outline delivery path already exists; refusing to overwrite progress with an older candidate")
    delivery_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = delivery_path.with_name(f".{delivery_path.name}.{action.action_id}.tmp")
    try:
        temporary.unlink(missing_ok=True)
        shutil.copyfile(candidate_path, temporary)
        os.replace(temporary, delivery_path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise ReportValidationError(f"could not copy retained outline candidate into the new delivery file: {exc}") from exc
    return True


def start_report(context: HandlerContext, action: SPAction) -> dict[str, Any]:
    from deerflow.sp.report.turns.adapter import session

    if session(context.state, thread_id=context.thread_id) is not None:
        raise ReportValidationError("bound follow-up must return through GitAgent before report execution")
    existing = report_context(context.state)
    if existing.status == "error":
        raise ReportValidationError(f"report ledger unavailable: {existing.error}")
    try:
        outputs_path = report_store.outputs_path_from_state(context.state)
    except report_store.ReportStoreError as exc:
        raise ReportValidationError(str(exc)) from exc
    with report_store.report_root_lock(outputs_path):
        current = report_context(context.state)
        if current.is_active:
            return {
                "report_id": current.report_id,
                "status": current.status,
                "started": False,
                "message": "An active report already exists; resume or continue it instead of starting a new one.",
            }
        if current.status == "error":
            raise ReportValidationError(f"report ledger unavailable: {current.error}")
        messages = _visible_human_messages(context.state)
        if not messages:
            raise ReportValidationError("cannot start a report without a visible user request")
        sections: list[str] = []
        inputs: list[dict[str, Any]] = []
        for index, message in enumerate(messages):
            text = message_to_text(message).strip()
            sections.append(f"## User input {index + 1}\n\n{text}")
            inputs.append(
                {
                    "text": text,
                    "source": "initial_user_request" if index == 0 else "user_message",
                    "source_message_id": _message_id(message),
                }
            )
        request_text = "\n\n".join(["# Report request", "", *sections]).strip()
        from deerflow.sp.report.length import normalize_contract

        supplied_lengths = [m.additional_kwargs["report_length"] for m in messages if "report_length" in m.additional_kwargs]
        action_length = normalize_contract(action.metadata.get("report_length"))
        length_contract = normalize_contract(supplied_lengths[-1]) if supplied_lengths else action_length
        if supplied_lengths and "report_length" in action.metadata and action_length != length_contract:
            raise ReportValidationError("start action report_length conflicts with the explicit user contract")
        report_id = report_store.allocate_report_id(outputs_path)
        paths = report_store.ReportPaths(outputs_path, report_id)
        ledger = ReportLedger.create(paths, request_text=request_text, inputs=inputs)
        if action.metadata.get("report_supplementary_registration_required") is True:
            ledger.payload["supplementary_registration_required"] = True
        if length_contract is not None:
            ledger.payload["length_contract"] = length_contract
        ledger.register_run(context.run_id)
        ledger.save()
        report_store.write_json_atomic(report_store.pointer_path(outputs_path), {"report_id": report_id})
        return {
            "report_id": report_id,
            "status": "active",
            "started": True,
            "request_chars": len(request_text),
            "input_ids": [item.get("input_id") for item in ledger.inputs()],
            "request_path": paths.virtual(paths.request),
        }


def resume_report(context: HandlerContext, action: SPAction) -> dict[str, Any]:
    context_info = report_context(context.state)
    if context_info.status == "error":
        raise ReportValidationError(f"report ledger unavailable: {context_info.error}")
    if not context_info.is_enabled:
        raise ReportValidationError("no report exists to resume")
    if context_info.status == "abandoned":
        raise ReportValidationError("cannot resume an abandoned report; start a new report instead")
    paths = _paths_for_context(context_info)
    from deerflow.sp.report.turns.adapter import current_turn, guard_sealed_report

    guard_sealed_report(context, context_info)
    if context_info.status == "delivered":
        dialogue = current_turn(context.state, thread_id=context.thread_id)
        if dialogue is not None:
            turn = dialogue[3]
            if turn is None or turn["status"] != "prepared" or turn.get("report_id") != context_info.report_id:
                raise ReportValidationError("bound follow-up requires GitAgent to fork before native resume")
    with report_store.report_lock(paths):
        ledger = ReportLedger.load(paths)
        ledger.register_run(context.run_id)
        if context_info.status == "delivered":
            delivered = ledger.payload.get("delivered") if isinstance(ledger.payload.get("delivered"), Mapping) else None
            ledger.payload.setdefault("delivery_history", []).append(dict(delivered) if delivered else None)
            ledger.payload["delivered"] = None
            ledger.payload["status"] = "active"
            ledger.payload["resumed_at"] = utc_now_iso()
            review = ledger.payload.get("review")
            if isinstance(review, dict):
                review["status"] = "stale"
                review["stale_reason"] = "delivered report resumed for revision"
                review["stale_at"] = utc_now_iso()
                for item in ledger.payload.get("reviews") or []:
                    if isinstance(item, dict) and item.get("review_id") == review.get("review_id"):
                        item["status"] = "stale"
                        item["stale_reason"] = "delivered report resumed for revision"
                        item["stale_at"] = utc_now_iso()
            final = ledger.payload.get("final_report")
            if isinstance(final, dict):
                final["status"] = "historical"
                final["is_current"] = False
                final["superseded_reason"] = "delivered report resumed for revision"
            for item in ledger.payload.get("final_reports") or []:
                if isinstance(item, dict) and item.get("status") == "current":
                    item["status"] = "historical"
                    item["is_current"] = False
                    item["superseded_reason"] = "delivered report resumed for revision"
            ledger.payload["final_report"] = None
            ledger.payload["resume"] = {
                "resumed_at": ledger.payload["resumed_at"],
                "resume_of_delivery_id": (delivered or {}).get("delivery_id"),
                "action_id": action.action_id,
                "run_id": context.run_id,
            }
            ledger.save()
        else:
            ledger.save()
        return {
            "report_id": context_info.report_id,
            "status": ledger.payload.get("status"),
            "resumed": True,
            "tree_version": (ledger.payload.get("tree") or {}).get("version") if isinstance(ledger.payload.get("tree"), Mapping) else 0,
            "control": ledger.control_summary(),
        }


def close_report(context: HandlerContext, action: SPAction, *, reason: str) -> dict[str, Any]:
    context_info = report_context(context.state)
    if not context_info.is_enabled:
        raise ReportValidationError("no report exists to close")
    from deerflow.sp.report.turns.adapter import guard_sealed_report

    guard_sealed_report(context, context_info)
    paths = _paths_for_context(context_info)
    with report_store.report_lock(paths):
        ledger = ReportLedger.load(paths)
        if ledger.payload.get("status") == "abandoned":
            return {"report_id": context_info.report_id, "status": "abandoned", "closed": False}
        input_id = str(action.metadata.get("report_input_id") or "").strip()
        if not input_id:
            raise ReportValidationError("closing a report requires metadata.report_input_id citing the user's cancellation input")
        input_record = ledger.input(input_id)
        if input_record is None:
            raise ReportValidationError(f"closing a report cites an unknown user input: {input_id}")
        clean_reason = str(reason or input_record.get("preview") or "").strip()
        if not clean_reason:
            raise ReportValidationError("closing a report requires an explicit reason")
        ledger.payload["status"] = "abandoned"
        ledger.payload["closed"] = {
            "reason": clean_reason,
            "input_id": input_id,
            "input_path": input_record.get("virtual_path"),
            "input_preview": input_record.get("preview"),
            "at": utc_now_iso(),
        }
        ledger.payload["outline_review_due"] = False
        ledger.save()
        result = {"report_id": context_info.report_id, "status": "abandoned", "closed": True, "reason": clean_reason}
    binding = ledger.payload.get("dialogue_turn")
    if isinstance(binding, dict):
        from deerflow.sp.report.turns.store import ReportTurnStore

        ReportTurnStore(paths.outputs_path, **binding["owner"]).end(binding["turn_id"], status="cancelled", diagnostic={"phase": "native_close", "run_id": context.run_id})
    return result


def prepare_delegation(
    action: SPAction,
    context: HandlerContext,
    task_metadata: dict[str, Any],
    context_refs: dict[str, Any],
) -> None:
    """Bind report identity and input packets before the executor runs."""
    from deerflow.sp.report.turns.local_edit import bind as bind_local_edit
    from deerflow.sp.report.turns.tools import bind_profile

    if bind_local_edit(action, context, task_metadata, context_refs):
        return
    if bind_profile(action, context, task_metadata, context_refs):
        return
    from deerflow.sp.report.turns.adapter import bind_outline_revision

    bind_outline_revision(action, context, task_metadata, context_refs)
    role = str(action.target_agent or "")
    from deerflow.sp.report.turns.adapter import current_turn

    dialogue = current_turn(context.state, thread_id=context.thread_id)
    if dialogue is not None:
        if role not in REPORT_DELEGATE_ROLES:
            raise ReportValidationError("bound report follow-ups require GitAgent and native report roles")
        if dialogue[3] is None or dialogue[3]["status"] != "executing":
            raise ReportValidationError("bound follow-up requires an executing GitAgent handoff before report delegation")
        working = report_context(context.state)
        if not working.is_active or working.report_id != dialogue[3].get("report_id"):
            raise ReportValidationError("bound report working copy is not the active native report")
    if role not in REPORT_DELEGATE_ROLES:
        return
    report = report_context(context.state)
    if report.status == "disabled":
        return
    if report.status == "error":
        raise ReportValidationError(f"report ledger unavailable; refusing unbound report delegation: {report.error}")
    if report.status in {"delivered", "abandoned"}:
        # Historical reports stay readable but do not bind new delegations.
        # Unrelated work proceeds through the ordinary role path; report work
        # must start a new report or explicitly resume the delivered one first.
        return
    paths = _paths_for_context(report)
    # Any report-bound delegation belongs to the current run, including an
    # Outline revision/integrate-review that continues an active report without
    # an explicit resume.  Register once here so role branches do not each need
    # a run-scoping patch.
    with report_store.report_lock(paths):
        ledger = ReportLedger.load(paths)
        ledger.register_run(context.run_id)
        ledger.save()
    if role == "reporter":
        key = str(task_metadata.get("report_write_key") or action.metadata.get("report_write_key") or "").strip()
        if not key:
            raise ReportValidationError("report Writer delegation requires metadata.report_write_key")
        with report_store.report_lock(paths):
            ledger = ReportLedger.load(paths)
            request = report_writing.require_write_request(ledger, key)
            node_ids = list(request.get("node_ids") or [])
            if len(node_ids) != 1:
                raise ReportValidationError(f"write request {key} must target exactly one node")
            if str(request.get("status") or "") in {"pending", "technical_failed"}:
                tree = report_packets.load_current_tree(ledger) or {}
                nodes = {str(node.get("node_id")): node for node in tree.get("nodes") or [] if isinstance(node, Mapping)}
                node = nodes.get(str(node_ids[0]))
                if node is None or node.get("kind") != "writable":
                    raise ReportValidationError(f"write request {key} targets an unknown/non-writable current node")
                if node.get("status") != "ready":
                    raise ReportValidationError(
                        f"write request {key} targets node {node_ids[0]} with status="
                        f"{node.get('status') or 'unknown'}; only a ready node may be dispatched "
                        "for writing. Complete the saved-material evidence locators in Outline or "
                        "register a research gap first; do not move evidence preparation into Writer."
                    )
            attempt = report_writing.begin_writer_attempt(ledger, key, action_id=action.action_id, node_id=str(node_ids[0]), run_id=context.run_id)
            basis = report_packets.writer_basis(ledger, str(node_ids[0]))
            packet = report_packets.build_writer_packet(
                ledger,
                write_key=key,
                node_id=str(node_ids[0]),
                draft_virtual_path=attempt["virtual_path"],
                basis=basis,
                prior_draft=attempt.get("prior_draft"),
            )
            ledger.save()
        task_metadata["report_id"] = report.report_id
        task_metadata["report_role"] = "writer"
        task_metadata["report_delegate_action_id"] = action.action_id
        task_metadata["report_write_key"] = key
        task_metadata["report_node_id"] = str(node_ids[0])
        task_metadata["report_draft_id"] = attempt["draft_id"]
        task_metadata["report_draft_path"] = attempt["virtual_path"]
        task_metadata["report_draft_basis"] = basis
        context_refs["report_packet"] = packet
        return
    if role == "writer":
        raise ReportValidationError("writer binding must come from a reporter delegation with report_write_key")
    if role == "researcher":
        raw_gap_ids = task_metadata.get("report_gap_ids", action.metadata.get("report_gap_ids"))
        gap_ids = _normalize_report_gap_ids(raw_gap_ids)
        with report_store.report_lock(paths):
            ledger = ReportLedger.load(paths)
            if not gap_ids:
                if ledger.payload.get("tree") or ledger.gaps():
                    raise ReportValidationError("pre-research is only available before the first outline; dispatch each registered gap with metadata.report_gap_ids")
                ledger.begin_research_action(action.action_id, [], allow_empty=True, kind="pre_research", run_id=context.run_id)
                ledger.save()
                packet = report_packets.build_pre_research_packet(ledger, action_id=action.action_id)
                task_metadata["report_pre_research"] = True
            else:
                ledger.begin_research_action(action.action_id, gap_ids, run_id=context.run_id)
                ledger.save()
                packet = report_packets.build_researcher_packet(ledger, gap_ids, action_id=action.action_id)
            task_metadata["report_id"] = report.report_id
            task_metadata["report_role"] = role
            task_metadata["report_delegate_action_id"] = action.action_id
            if gap_ids:
                task_metadata["report_gap_ids"] = gap_ids
            context_refs["report_packet"] = packet
        return
    with report_store.report_lock(paths):
        ledger = ReportLedger.load(paths)
        raw_report_task = task_metadata.get("report_task") or action.metadata.get("report_task")
        if raw_report_task is None and ledger.payload.get("tree"):
            raise ReportValidationError("outline report_task metadata is required after the initial plan")
        report_task = str(raw_report_task or "plan").strip().lower()
        if report_task not in {"plan", "revise", "integrate_review"}:
            raise ReportValidationError("report_task must be plan, revise, or integrate_review")
        if not ledger.payload.get("tree"):
            if action.metadata.get("report_supplementary_registration_required") is True or task_metadata.get("report_supplementary_registration_required") is True:
                ledger.payload["supplementary_registration_required"] = True
                ledger.save()
            if ledger.payload.get("supplementary_registration_required") is True:
                task_metadata["report_supplementary_registration_required"] = True
        origin = str(task_metadata.get("report_acceptance_origin") or action.metadata.get("report_acceptance_origin") or "")
        if report_task == "integrate_review" and origin != "harness":
            raise ReportValidationError("integration review is harness-owned; Central must not delegate integrate_review")
        if origin == "harness":
            claimed_action_id = str(task_metadata.get("report_acceptance_action_id") or action.metadata.get("report_acceptance_action_id") or "")
            from deerflow.sp.report import acceptance as report_acceptance

            pending_action_id = str(report_acceptance.acceptance_state(ledger).get("pending_action_id") or "")
            if not claimed_action_id or not pending_action_id:
                raise ReportValidationError("fixed acceptance action identity must be registered by the host")
            if claimed_action_id != action.action_id or pending_action_id != action.action_id:
                raise ReportValidationError("fixed acceptance action identity does not match the host-registered pending action")
        if report_task == "integrate_review":
            report_assembly.ensure_candidate(ledger)
            packet = report_packets.build_integrate_review_packet(ledger)
        else:
            packet = report_packets.build_outline_packet(ledger)
            delivery_path = _outline_delivery_path(ledger.paths, action.action_id)
            protocol_error = context.state.get("sp_report_protocol_error") if isinstance(context.state, Mapping) else None
            requires_file = isinstance(protocol_error, Mapping) and bool(protocol_error.get("outline_delivery_required"))
            instruction = (
                "Prefer report_submit_outline(tree=the_complete_object) from this first Outline attempt; "
                "the host serializes it at this assigned file path. As a fallback write the complete tree JSON "
                "using write_file; use append=True for later chunks and read_file "
                "before appending. Do not try to fit a large tree into one response. Return "
                "artifact_content=null and this path in artifact_metadata."
            )
            structured = report_task == "revise" and any(gap.get("status") == "awaiting_outline" and ledger.has_returned_research(str(gap.get("gap_id") or "")) for gap in ledger.gaps())
            contract = ledger.payload.get("length_contract") or {}
            compact = bool(contract.get("compact_outline") and contract.get("outline_body_budget_range"))
            submit_only = structured or compact
            task_metadata["report_outline_structured"] = structured
            if submit_only:
                instruction = (
                    "Submit the complete tree with report_submit_outline(tree=the_complete_object), "
                    "including on this first Outline attempt and any file-delivery retry. "
                    "write_file is not available; do not plan file chunks or return an inline tree. "
                    "The host serializes and validates the object at the assigned path. "
                    "After validation succeeds, return artifact_content=null and the actual returned "
                    "tree_path in the compact file-delivery envelope."
                )
            if structured:
                instruction = (
                    "Structured consolidation delivery is required: submit the complete tree with report_submit_outline. "
                    "write_file is not available; do not build a partial JSON file or return an inline tree. "
                    "Use the returned tree_path in the compact file-delivery envelope only after validation succeeds. "
                    "Material IDs own their canonical source IDs; the host corrects a known material/source mismatch in one deterministic pass. "
                    "For any remaining identifier error, correct once using the existing catalog; do not spend the remaining ReAct budget retrying."
                )
            if submit_only:
                instruction += (
                    " Known material/source mismatches are corrected from the registered material identity. "
                    "For a budget-only validation error with candidate_budget_patch feedback, use "
                    "report_patch_outline_budget with its two exact candidate hashes and node_budgets; "
                    "omit accepted-tree base fields and dispositions. Reuse the staged tree instead of "
                    "serializing it again. Normal evidence, research and acceptance checks still apply."
                )
            if ledger.has_any_returned_gap_research():
                instruction += (
                    " This is the fixed-round consolidation: all selected research attempts have returned. "
                    "Do not register new automatic research; use the saved materials, put the used material ids/"
                    "locators/use into the corresponding node evidence, resolve supported needs, close optional "
                    "targets as not_needed optional, and leave only a genuinely unsupported hard requirement "
                    "awaiting_user."
                )
            if requires_file and not submit_only:
                instruction = (
                    "This Outline retry requires file delivery. Prefer report_submit_outline(tree=the_complete_object) "
                    "to stage it at the host-assigned path. As a fallback use write_file with complete tree JSON; "
                    "use append=True for later chunks and read_file "
                    "before appending. Do not return the tree inline and do not omit any awaiting_outline "
                    "gap from gap_outcomes. Return artifact_content=null and this path in artifact_metadata."
                )
            if report_task == "revise" and ledger.payload.get("dialogue_turn") and not structured:
                current_tree = report_packets.load_current_tree(ledger) or {}
                current_draft_nodes = sorted(str(draft["node_id"]) for draft in ledger.payload.get("drafts", []) if draft.get("is_current"))
                present_nodes = sorted(str(node.get("node_id")) for node in current_tree.get("nodes", []) if node.get("node_id"))
                saved_materials = sorted(str(material.get("material_id")) for material in ledger.payload.get("materials", []) if material.get("material_id"))
                instruction += (
                    f" Current canonical draft node IDs={json.dumps(current_draft_nodes)}. "
                    "Select each exactly once using keep_nodes/rewrite_nodes/drop_nodes; container nodes and new nodes are excluded. "
                    "Use tree.draft_dispositions=[] with these arguments. "
                    f" Current unapplied input IDs={json.dumps(ledger.unapplied_input_ids())}; "
                    "only user_decisions are limited to these unapplied IDs. "
                    f"Known requirement input IDs={json.dumps([row['input_id'] for row in ledger.inputs()])}; "
                    "bind requirements to a known input ID, mapping any historical input absent from this ledger to the current derived requirement. "
                    f"Current tree node IDs={json.dumps(present_nodes)}; removed_node_ids may contain "
                    "only IDs from this list newly removed by this turn, never old deletions. "
                    f"Already saved material IDs={json.dumps(saved_materials)}; do not claim an unknown "
                    "material has already been checked. Register new research gaps without inventing IDs."
                )
            rejected = ledger.payload.get("rejected_outline")
            if report_task in {"plan", "revise"} and isinstance(rejected, Mapping):
                copied = _copy_rejected_outline_to_delivery(ledger, action, delivery_path)
                candidate_virtual = str(rejected.get("virtual_path") or "").strip()
                candidate_host = str(rejected.get("path") or "").strip()
                if copied:
                    instruction += " The current delivery contains a byte-for-byte copy of the retained rejected candidate."
                elif candidate_virtual:
                    instruction += f" Recovery basis: read report_packet.rejected_outline.virtual_path ({candidate_virtual}) and write the corrected tree only to this independent delivery path."
                if submit_only:
                    instruction += (
                        " Read the retained candidate's relevant tail to identify incomplete progress. "
                        "Recover a complete corrected tree object and submit it with report_submit_outline; "
                        "do not append file fragments. Preserve valid planning work and any newer delivery progress."
                    )
                else:
                    instruction += (
                        " Read the current delivery tail first; if it ends before the tree is closed, append only the missing suffix; if it has a mid-file error, correct that part normally. Do not overwrite newer delivery progress."
                    )
                instruction += (
                    " Use report_packet.tree as the complete accepted baseline when present; the rejected "
                    "candidate is retained progress, not a new complete scope. "
                    "Complete accepted node identities, or make a "
                    "legal structural change through removed_node_ids; do not treat the candidate's node count "
                    "as the complete planning range. Keep the original candidate unchanged and use the existing "
                    "schema, scope and tree acceptance checks."
                )
                if candidate_host:
                    # Keep the existing recovery metadata name: Central already
                    # passes this path, and the executor/prompt can use it for
                    # diagnostics without introducing a second submission protocol.
                    task_metadata["rejected_candidate_path"] = candidate_host
            packet["delivery"] = {
                "mode": "required_file" if requires_file else "optional_file",
                "path": ledger.paths.virtual(delivery_path),
                "allow_chunked_write": not submit_only,
                "instruction": instruction,
            }
            task_metadata["outline_delivery_path"] = str(delivery_path)
            task_metadata["outline_delivery_required"] = requires_file
    task_metadata["report_id"] = report.report_id
    task_metadata["report_role"] = role
    task_metadata["report_task"] = report_task
    task_metadata["report_delegate_action_id"] = action.action_id
    context_refs["report_packet"] = packet


def _normalize_report_gap_ids(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ReportValidationError("report_gap_ids must be a list of non-empty gap ids")
    return list(dict.fromkeys(item.strip() for item in value))


def configure_report_subagent(
    task: SPSubagentTask,
    *,
    state: Mapping[str, Any] | None,
    available_tools: list[Any],
    subagent_config: Any,
) -> tuple[Any, list[Any], str | None]:
    """Assemble one report role's prompt, Skill, and tool set."""
    role = str(task.metadata.get("report_role") or "")
    if task.metadata.get("report_writer_first"):
        from deerflow.sp.report.turns.local_edit import configure

        return configure(task, state, subagent_config)
    if role == "git_agent":
        from deerflow.sp.report.turns.tools import configure

        return configure(task, state, subagent_config)
    if role not in REPORT_DELEGATE_ROLES:
        return subagent_config, available_tools, None
    report = active_report_required(state)
    if task.metadata.get("report_id") != report.report_id:
        raise ReportValidationError("report delegation identity does not match the active report")
    if role == "reporter":
        raise ReportValidationError("reporter must be bound as a writer delegation with report_write_key")
    paths = report_store.ReportPaths(report.outputs_path, report.report_id)  # type: ignore[arg-type]
    role_ledger = ReportLedger.load(paths) if role in {"outline", "writer"} else None
    length_contract = (role_ledger.payload.get("length_contract") or {}) if role_ledger is not None else {}
    length_enabled = role in {"outline", "writer"} and bool(length_contract)
    compact_outline = bool(length_contract.get("compact_outline")) or (role == "researcher" and task.context_refs.get("report_packet", {}).get("compact_outline") is True)
    if role in {"outline", "writer"} and role_ledger is not None and role_ledger.payload.get("dialogue_turn"):
        from deerflow.sp.report.turns.adapter import scoped_write_tool

        destination = (
            Path(str(task.metadata.get("outline_delivery_path") or _outline_delivery_path(paths, task.action_id))) if role == "outline" else paths.draft_file(str(task.metadata["report_node_id"]), str(task.metadata["report_draft_id"]))
        )
        available_tools = [scoped_write_tool(tool, paths, destination) if getattr(tool, "name", None) == "write_file" else tool for tool in available_tools]
    tools_by_name = {str(getattr(tool, "name", "")): tool for tool in available_tools}
    if role in {"outline", "researcher"} and not task.metadata.get("report_summary_repair") and not task.metadata.get("report_supplement_repair"):
        from deerflow.sp.report.read_material import build_read_material_tool

        read_material_tool = build_read_material_tool(paths=paths)
        tools_by_name["report_read_material"] = read_material_tool
        available_tools = [*available_tools, read_material_tool]
    if role == "outline":
        report_task = str(task.metadata.get("report_task") or "plan").strip().lower()
        # A rejected initial plan may be retried as "revise". Until a tree
        # is accepted, the ledger's fixed research prerequisite still applies,
        # just as it does in native submit/acceptance validation.
        require_registration = bool(
            report_task in {"plan", "revise"} and not role_ledger.payload.get("tree") and (task.metadata.get("report_supplementary_registration_required") or role_ledger.payload.get("supplementary_registration_required"))
        )
        structured = bool(task.metadata.get("report_outline_structured"))
        qwen_outline = bool(length_contract.get("outline_body_budget_range"))
        qwen_submit_only = qwen_outline and compact_outline
        if report_task == "integrate_review":
            selected = [tools_by_name[name] for name in [*REPORT_READ_TOOLS, "report_read_material"] if name in tools_by_name]
        else:
            selected = [tools_by_name[name] for name in [*REPORT_READ_TOOLS, "report_read_material", "write_file"] if name in tools_by_name]
            if "write_file" in tools_by_name and tools_by_name["write_file"] not in selected:
                selected.append(tools_by_name["write_file"])
        if "read_file" not in tools_by_name:
            raise ReportValidationError("report outline requires a configured read_file tool to read saved materials")
        if report_task != "integrate_review" and not (structured or compact_outline) and "write_file" not in tools_by_name:
            raise ReportValidationError("report outline requires write_file for file delivery")
        register_tool = None
        user_material_tool = None
        if report_task != "integrate_review":
            register_tool = build_register_research_request_tool(paths=paths, action_id=task.action_id)
            selected.append(register_tool)
            user_material_tool = build_register_user_material_tool(paths=paths)
            selected.append(user_material_tool)
            from deerflow.sp.report.submit_outline import build_submit_outline_tool

            submit_tool = build_submit_outline_tool(
                paths=paths,
                delivery_path=Path(str(task.metadata.get("outline_delivery_path") or _outline_delivery_path(paths, task.action_id))),
                normalize_sources=structured or qwen_submit_only,
                require_research_registration=require_registration,
                allow_staged_budget_patch=length_enabled and qwen_outline and (structured or compact_outline),
            )
            selected.append(submit_tool)
            available_tools = [*available_tools, submit_tool]
            if length_enabled:
                from deerflow.sp.report.submit_outline import build_patch_outline_budget_tool

                patch_tool = build_patch_outline_budget_tool(
                    paths=paths,
                    delivery_path=Path(str(task.metadata.get("outline_delivery_path") or _outline_delivery_path(paths, task.action_id))),
                    allow_staged_budget_patch=qwen_outline and (structured or compact_outline),
                    normalize_sources=structured or qwen_submit_only,
                    require_research_registration=require_registration,
                )
                selected.append(patch_tool)
                available_tools = [*available_tools, patch_tool]
        from deerflow.sp.report.phase_prompts import compact_outline_prompt as qwen_compact_prompt
        from deerflow.sp.report.phase_prompts import outline_role_prompt, outline_skill_sections
        from deerflow.sp.report.prompts import compact_outline_prompt

        outline_packet = task.context_refs.get("report_packet", {})
        if report_task == "integrate_review":
            prompt = REPORT_INTEGRATE_REVIEW_PROMPT
        elif qwen_outline:
            prompt = outline_role_prompt(outline_packet, report_task)
        else:
            prompt = REPORT_OUTLINE_PROMPT
        if length_enabled:
            from deerflow.sp.report.prompts import REPORT_LENGTH_PROMPT

            if report_task != "integrate_review" or not qwen_outline:
                compact_prompt = qwen_compact_prompt(outline_packet) if qwen_outline else compact_outline_prompt(length_contract)
                prompt = _join_prompt(prompt, compact_prompt if compact_outline else REPORT_LENGTH_PROMPT)
            if length_contract.get("outline_budget_selection") and report_task != "integrate_review":
                from deerflow.sp.report.prompts import REPORT_OUTLINE_BUDGET_SELECTION_PROMPT

                prompt = _join_prompt(prompt, REPORT_OUTLINE_BUDGET_SELECTION_PROMPT)
            if report_task == "integrate_review" and length_contract.get("length_auto_revision") is False:
                prompt = _join_prompt(
                    prompt,
                    "FIRST-PASS LENGTH POLICY: keep the original content-review criteria. Record length concerns as advisory only. "
                    "Do not request compression or rewrites solely for length; the host measures the range and stops a length-only failure. "
                    "Required-content blockers still follow the native content-revision path.",
                )
        if ReportLedger.load(paths).payload.get("dialogue_turn") and report_task == "revise":
            from deerflow.sp.report.turns.adapter import skill

            prompt = _join_prompt(prompt, skill("report-revision-plan"))
        if ReportLedger.load(paths).payload.get("dialogue_turn") and report_task == "integrate_review":
            prompt = _join_prompt(
                prompt,
                "Return the native completion envelope, not bare review JSON: "
                '{"summary":"...","artifact_type":"integration_review",'
                '"artifact_metadata":{"report_task":"integrate_review"},'
                '"artifact_content":{"inputs_digest":"<packet digest>",'
                '"reviewed_candidate_sha256":"<packet candidate hash>","review":{...}}}. '
                "Keep the normal review fields and checks; the envelope is required for host acceptance.",
            )
        disallowed_tools = list(subagent_config.disallowed_tools or [])
        if report_task == "integrate_review":
            disallowed_tools = list(dict.fromkeys([*disallowed_tools, "write_file"]))
        elif structured or compact_outline:
            selected = [tool for tool in selected if getattr(tool, "name", None) != "write_file"]
            disallowed_tools = list(dict.fromkeys([*disallowed_tools, "write_file"]))
        elif "write_file" in disallowed_tools:
            disallowed_tools = [name for name in disallowed_tools if name != "write_file"]
        config = replace(
            subagent_config,
            system_prompt=_join_prompt(subagent_config.system_prompt, prompt),
            tools=[str(getattr(tool, "name", "")) for tool in selected],
            disallowed_tools=disallowed_tools,
            skills=["report-outline", *(["report-word-budget"] if length_enabled else [])],
            skill_prompt_sections=outline_skill_sections(outline_packet, report_task, length_contract) if qwen_outline else None,
            report_outline_evidence_packet=(
                dict(outline_packet, **({"supplementary_registration_required": True} if require_registration else {}))
                if report_task in {"plan", "revise"} and qwen_submit_only and outline_packet.get("materials") and not outline_packet.get("drafts") and not outline_packet.get("rejected_outline")
                else None
            ),
            max_turns=max(REPORT_SUBAGENT_MAX_TURNS, subagent_config.max_turns),
        )
        if report_task != "integrate_review":
            config = replace(
                config,
                max_turns=max(350, config.max_turns),
                tool_call_limit=50,
                finalize_after_tool_calls=30,
                finalize_keep_tools=["report_submit_outline", "read_file", "report_register_research_request", "report_save_user_material"] + ([] if structured or compact_outline else ["write_file"]),
                finalize_token_fraction=0.5,
                repair_invalid_tool_calls=True,
                bound_outline_source_correction=structured,
                require_outline_submission=qwen_outline and (structured or compact_outline),
                require_outline_research_registration=(require_registration and compact_outline and not any(gap.get("status") == "open" and gap.get("gap_id") for gap in outline_packet.get("gaps", []) if isinstance(gap, Mapping))),
            )
            if length_enabled:
                config = replace(config, finalize_keep_tools=[*config.finalize_keep_tools, "report_patch_outline_budget"])
        extra_tools = [tool for tool in (register_tool, user_material_tool) if tool is not None]
        return config, [*available_tools, *extra_tools], role

    if role == "writer":
        if "write_file" not in tools_by_name:
            raise ReportValidationError("report Writer requires a configured write_file tool")
        selected = [tools_by_name[name] for name in [*REPORT_READ_TOOLS, "write_file"] if name in tools_by_name]
        writer_prompt = REPORT_WRITER_PROMPT
        if length_enabled:
            from deerflow.sp.report.length import build_measure_draft_tool
            from deerflow.sp.report.prompts import REPORT_LENGTH_PROMPT, compact_writer_prompt

            # Lower generation targets use automatic host completion counting.
            # Exclude optional model checks in this explicitly scoped mode.
            if not compact_outline and not task.context_refs.get("report_packet", {}).get("length", {}).get("generation"):
                measure_tool = build_measure_draft_tool(
                    paths=paths, node_id=str(task.metadata.get("report_node_id") or ""), write_key=str(task.metadata.get("report_write_key") or ""), draft_id=str(task.metadata.get("report_draft_id") or ""), action_id=task.action_id
                )
                selected.append(measure_tool)
                available_tools = [*available_tools, measure_tool]
            writer_prompt = _join_prompt(writer_prompt, compact_writer_prompt(length_contract) if compact_outline else REPORT_LENGTH_PROMPT)
            length_packet = task.context_refs.get("report_packet", {}).get("length", {})
            if (length_packet.get("contract") or {}).get("writer_submission_limit"):
                writer_prompt = _join_prompt(
                    writer_prompt,
                    "SUBMISSION LIMIT MODE: write_file checks the entire chapter before saving it. "
                    "Submit a complete body with append=false. An overlong proposal is not saved. "
                    "If rejected, use the returned actual count to submit one complete concise replacement, "
                    "aiming at target_words rather than the maximum. This single resubmission is an "
                    "explicit exception to the routine no-node-rewrite guidance. "
                    "The configured writer_submission_tolerance_percent "
                    "is a host saving tolerance, not a larger writing target. "
                    "Two proposals total; "
                    "no fragments, no truncation, and no success claim without a successful save.",
                )
            assigned = length_packet.get("generation") or length_packet.get("node")
            if not isinstance(assigned, Mapping):
                raise ReportValidationError("budgeted Writer requires its host-assigned chapter length")
            from deerflow.sp.report.length import COUNTER_VERSION, node_budget

            assigned = node_budget({"node_id": task.metadata.get("report_node_id"), "constraints": assigned})
            target_min_percent = length_contract.get("writer_target_min_percent")
            if target_min_percent is not None:
                chapter_target = assigned["target_words"]
                suggested_min = (chapter_target * target_min_percent + 99) // 100
                writer_prompt = _join_prompt(
                    writer_prompt,
                    f"Aim for {suggested_min}–{chapter_target} estimated words in this chapter. "
                    "Use the space to explain the reasoning, evidence and qualifications for each "
                    "assigned argument. Keep distinct arguments developed, with supported content.",
                )
            chapter_constraints = task.context_refs.get("report_packet", {}).get("basis", {}).get("node_spec", {}).get("constraints", {})
            plan_fields = {key: chapter_constraints[key] for key in ("paragraph_plan", "scope_exclusions") if key in chapter_constraints}
            writer_prompt = _join_prompt(
                writer_prompt,
                "<assigned-chapter-length>\n"
                + json.dumps(
                    {"node_id": task.metadata.get("report_node_id"), **assigned, **plan_fields, "scope": "chapter_body", "counter_version": COUNTER_VERSION, "complete_draft_required": True, "truncate_allowed": False},
                    ensure_ascii=False,
                )
                + "\n</assigned-chapter-length>\n"
                "Plan a complete chapter within these numbers before writing. Use concise language, "
                "reserve space for the conclusion and required qualifications, and save a finished body. "
                "The maximum is the chapter's content limit, not a point where generation should be cut off. "
                "When paragraph_plan exists, write one paragraph per item, fit its purpose and budget, "
                "omit scope_exclusions and keep the conclusion complete. Do not output the plan or a claimed word count.",
            )
        dialogue_turn = ReportLedger.load(paths).payload.get("dialogue_turn")
        if dialogue_turn:
            from deerflow.sp.report.turns.adapter import skill

            writer_prompt = _join_prompt(writer_prompt, skill("report-node-revision"))
            node_spec = task.context_refs.get("report_packet", {}).get("basis", {}).get("node_spec", {})
            writer_prompt = _join_prompt(
                writer_prompt,
                "<current-followup-writing-scope>\n"
                + json.dumps({"current_edit": dialogue_turn.get("resolved_query"), "assigned_node_id": task.metadata.get("report_node_id"), "current_node_constraints": node_spec.get("constraints", {})}, ensure_ascii=False)
                + "\n</current-followup-writing-scope>\n"
                "The old report's total length is not this node's length. Follow the current edit and "
                "this node's approx_chars share. For a short allocated subsection, use one compact paragraph "
                "with the essential supported mechanism and labeled advice; optional detailed arguments "
                "must fit that same share. Do not write a 600-character section for a 180-character share.",
            )
        config = replace(
            subagent_config,
            system_prompt=writer_prompt,
            loop_warning_instruction=(
                "[REPORT WRITER DELIVERY] Stop exploring: do not search, grep, list directories or read more evidence. "
                "Use the evidence already collected to finish only your assigned node body. "
                f"Call write_file to save it at {task.metadata.get('report_draft_path')} before returning the completion envelope. "
                "A tool warning is not proof that the draft was saved. Do not claim completion or created_paths without a successful write. "
                "Keep the existing call, token and time budgets; this instruction grants no retries or extra budget."
            ),
            tools=[str(getattr(tool, "name", "")) for tool in selected],
            skills=["report-node-writing", *(["report-word-budget"] if length_enabled else [])],
            report_writer_length={
                "outputs_path": str(paths.outputs_path),
                "report_id": paths.report_id,
                "node_id": str(task.metadata.get("report_node_id") or ""),
                "write_key": str(task.metadata.get("report_write_key") or ""),
                "draft_id": str(task.metadata.get("report_draft_id") or ""),
                "action_id": task.action_id,
            }
            if length_enabled
            else None,
            max_turns=max(350, subagent_config.max_turns),
            tool_call_limit=50,
        )
        return config, list(available_tools), role

    from deerflow.sp.report.prompts import REPORT_PRE_RESEARCH_PROMPT
    from deerflow.sp.report.research_delivery import REPAIR_OUTPUT_INSTRUCTION, is_markdown_research
    from deerflow.sp.report.supplement_delivery import OUTPUT_INSTRUCTION, REPAIR_INSTRUCTION, is_supplement

    supplement = is_supplement(task)
    from deerflow.sp.report.research_continuation import CONTINUE_INSTRUCTION, RESEARCH_OUTPUT_LIMIT

    subagent_config = replace(subagent_config, max_output_tokens=RESEARCH_OUTPUT_LIMIT)
    if task.metadata.get("report_output_continuation"):
        return (
            replace(subagent_config, system_prompt=CONTINUE_INSTRUCTION, tools=[], skills=[], output_format="markdown", max_turns=20, max_output_tokens=min(RESEARCH_OUTPUT_LIMIT, int(task.metadata["report_delivery_output_limit"]))),
            [],
            role,
        )
    if supplement and task.metadata.get("report_supplement_repair"):
        return replace(subagent_config, system_prompt=REPAIR_INSTRUCTION, tools=[], skills=[], output_format="markdown", max_turns=20), [], role
    markdown = is_markdown_research(task)
    if markdown and task.metadata.get("report_summary_repair"):
        return replace(subagent_config, system_prompt=REPAIR_OUTPUT_INSTRUCTION, tools=[], skills=[], output_format="markdown", max_turns=20), [], role

    fetch_tool = tools_by_name.get("web_fetch")
    if fetch_tool is None:
        raise ReportValidationError("report research requires a configured web_fetch tool")
    gap_ids = _normalize_report_gap_ids(task.metadata.get("report_gap_ids"))
    material_tool = build_fetch_material_tool(
        paths=paths,
        action_id=task.action_id,
        gap_ids=gap_ids,
        fetch_tool=fetch_tool,
    )
    selected = [tools_by_name[name] for name in [*REPORT_READ_TOOLS, "report_read_material"] if name in tools_by_name]
    effective_tools = list(available_tools)
    if "web_search" in tools_by_name:
        search_tool = tools_by_name["web_search"]
        if "deerflow.community.deepseek_tools." in _tool_provider_module(search_tool):
            search_tool = build_search_material_tool(paths=paths, action_id=task.action_id, gap_ids=gap_ids, search_tool=search_tool)
            effective_tools = [item for item in effective_tools if getattr(item, "name", None) != "web_search"]
            effective_tools.append(search_tool)
        selected.append(search_tool)
    selected.append(material_tool)
    research_prompt = REPORT_RESEARCH_PROMPT
    if supplement:
        research_prompt = REPORT_RESEARCH_PROMPT.split("- Return one detailed, theme-organized research synthesis", 1)[0] + "\n" + OUTPUT_INSTRUCTION + "\n</report-research-mode>"
    scoped_research_prompt = REPORT_PRE_RESEARCH_PROMPT if markdown else _join_prompt(subagent_config.system_prompt, research_prompt)
    if compact_outline:
        from deerflow.sp.report.prompts import REPORT_COMPACT_RESEARCH_PROMPT

        scoped_research_prompt = _join_prompt(scoped_research_prompt, REPORT_COMPACT_RESEARCH_PROMPT)
    config = replace(
        subagent_config,
        system_prompt=scoped_research_prompt,
        tools=[str(getattr(tool, "name", "")) for tool in selected],
        skills=["report-research"],
        output_format="markdown" if markdown or supplement else subagent_config.output_format,
        max_turns=max(350, subagent_config.max_turns),
        tool_call_limit=50,
        finalize_after_tool_calls=40,
    )
    return config, [*effective_tools, material_tool], role


def _join_prompt(base: str | None, section: str) -> str:
    return "\n\n".join(part for part in (str(base or "").strip(), section.strip()) if part)


def handle_success(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
    *,
    artifact_adapter: SPArtifactAdapter,
    delegate_entry: StackMemoryEntry,
    executor: Any = None,
) -> HandlerResult | None:
    from deerflow.sp.report.turns.adapter import record_result

    record_result(context, task, result)
    role = str(task.metadata.get("report_role") or "")
    if task.metadata.get("report_writer_first"):
        from deerflow.sp.report.turns.local_edit import accept

        return accept(action, context, result, task, artifact_adapter=artifact_adapter, delegate_entry=delegate_entry)
    if role == "git_agent":
        from deerflow.sp.report.turns.tools import accept

        return accept(action, context, result)
    if role == "outline":
        if str(task.metadata.get("report_task") or "").strip().lower() == "integrate_review":
            return _accept_integrate_review(action, context, result, task, artifact_adapter=artifact_adapter, delegate_entry=delegate_entry)
        return _accept_outline(action, context, result, task, artifact_adapter=artifact_adapter, delegate_entry=delegate_entry)
    if role == "researcher":
        from deerflow.sp.report.research_delivery import is_markdown_research, prepare_delivery

        if is_markdown_research(task):
            ledger = ledger_for_state(context.state)
            previous = ledger.action(action.action_id)
            if previous is None or previous.get("status") != "completed":
                result = prepare_delivery(result, task, ledger, executor)
        from deerflow.sp.report.supplement_delivery import is_supplement
        from deerflow.sp.report.supplement_delivery import prepare as prepare_supplement

        if is_supplement(task):
            ledger = ledger_for_state(context.state)
            previous = ledger.action(action.action_id)
            if previous is None or previous.get("status") != "completed":
                result = prepare_supplement(result, task, ledger, executor)
        return _accept_research(action, context, result, task, artifact_adapter=artifact_adapter, delegate_entry=delegate_entry)
    if role == "writer":
        return _accept_writer(action, context, result, task, artifact_adapter=artifact_adapter, delegate_entry=delegate_entry)
    return None


def handle_failure(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
) -> None:
    from deerflow.sp.report.turns.adapter import record_result

    record_result(context, task, result)
    report_role = str(task.metadata.get("report_role") or "")
    if task.metadata.get("report_writer_first"):
        from deerflow.sp.report.turns.local_edit import fail

        fail(context, {"error": str(result.error), "stop_reason": result.stop_reason}, cancelled=result.status.value == "cancelled", action_id=action.action_id)
        return
    if report_role == "git_agent":
        from deerflow.sp.report.turns.tools import fail_profile

        fail_profile(context, result)
        return
    report_task = str(task.metadata.get("report_task") or "").strip().lower()
    report_origin = str(task.metadata.get("report_acceptance_origin") or action.metadata.get("report_acceptance_origin") or "")
    if result.status.value == "cancelled" and report_role == "outline" and report_task in {"integrate_review", "revise"} and report_origin == "harness":
        report = report_context(context.state)
        if report.is_active:
            try:
                paths = _paths_for_context(report)
                with report_store.report_lock(paths):
                    ledger = ReportLedger.load(paths)
                    from deerflow.sp.report import acceptance as report_acceptance

                    acceptance = report_acceptance.acceptance_state(ledger)
                    acceptance["status"] = "cancelled"
                    acceptance["pending_action_id"] = None
                    acceptance["retry_kind"] = None
                    ledger.save()
            except Exception:  # noqa: BLE001 - preserve the real cancellation
                pass
        return
    if report_role == "outline" and report_task in {"integrate_review", "revise"} and report_origin == "harness":
        report = report_context(context.state)
        if report.is_active:
            try:
                paths = _paths_for_context(report)
                with report_store.report_lock(paths):
                    ledger = ReportLedger.load(paths)
                    from deerflow.sp.report import acceptance as report_acceptance

                    acceptance = report_acceptance.acceptance_state(ledger)
                    acceptance["status"] = "technical_failed"
                    acceptance["retry_kind"] = "review" if report_task == "integrate_review" else "revise"
                    acceptance["technical_failure_count"] = int(acceptance.get("technical_failure_count") or 0) + 1
                    ledger.save()
            except Exception:  # noqa: BLE001 - preserve the real execution failure
                pass
        return
    if report_role == "writer":
        key = str(task.metadata.get("report_write_key") or "")
        report = report_context(context.state)
        if report.is_active:
            try:
                paths = _paths_for_context(report)
                with report_store.report_lock(paths):
                    ledger = ReportLedger.load(paths)
                    report_writing.fail_writer_attempt(
                        ledger,
                        key=key,
                        action_id=action.action_id,
                        error=result.error or f"writer delegation failed: {result.status.value}",
                    )
                    ledger.save()
            except Exception:  # noqa: BLE001 - preserve the real execution error
                pass
        return
    if str(task.metadata.get("report_role") or "") != "researcher":
        return
    report = report_context(context.state)
    if not report.is_active:
        return
    try:
        paths = _paths_for_context(report)
        with report_store.report_lock(paths):
            ledger = ReportLedger.load(paths)
            ledger.fail_research_action(action.action_id, result.error or f"research delegation failed: {result.status.value}")
            ledger.save()
    except Exception:  # noqa: BLE001 - failure bookkeeping must not replace the real error
        return


def fail_delegation_action(state: Mapping[str, Any] | None, action_id: str, error: str, *, task: SPSubagentTask | None = None) -> None:
    """Release an in-flight report action after an executor exception."""
    report = report_context(state)
    if not report.is_active:
        return
    try:
        paths = _paths_for_context(report)
        with report_store.report_lock(paths):
            ledger = ReportLedger.load(paths)
            key = ""
            if task is not None and str(task.metadata.get("report_role") or "") == "writer":
                key = str(task.metadata.get("report_write_key") or "").strip()
            if not key:
                request = next(
                    (item for item in report_writing.write_requests(ledger) if action_id in {attempt.get("action_id") for attempt in item.get("attempts") or [] if isinstance(attempt, Mapping)}),
                    None,
                )
                key = str((request or {}).get("key") or "")
            if key:
                report_writing.fail_writer_attempt(ledger, key=key, action_id=action_id, error=error)
            else:
                ledger.fail_research_action(action_id, error)
            ledger.save()
    except Exception:  # noqa: BLE001 - the original execution error is more useful
        return


def _accept_integrate_review(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
    *,
    artifact_adapter: SPArtifactAdapter,
    delegate_entry: StackMemoryEntry,
) -> HandlerResult:
    report = active_report_required(context.state)
    paths = _paths_for_context(report)
    with report_store.report_lock(paths):
        return _accept_integrate_review_locked(
            action,
            context,
            result,
            task,
            artifact_adapter=artifact_adapter,
            delegate_entry=delegate_entry,
            paths=paths,
        )


def _parse_integration_review(result: SPSubagentResult) -> dict[str, Any]:
    metadata = result.artifact_metadata if isinstance(result.artifact_metadata, Mapping) else {}
    if str(metadata.get("report_task") or "") != "integrate_review":
        raise ReportValidationError("integration review result must declare artifact_metadata.report_task=integrate_review")
    raw = result.artifact_content
    if isinstance(raw, str):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ReportValidationError("integration review artifact_content must be a JSON object") from exc
    elif isinstance(raw, Mapping):
        payload = dict(raw)
    else:
        raise ReportValidationError("integration review artifact_content must be a JSON object")
    review = payload.get("review")
    if not isinstance(review, Mapping):
        raise ReportValidationError("integration review artifact_content.review is required")
    status = str(review.get("status") or "").strip().lower()
    outcome = str(review.get("outcome") or "").strip().lower()
    if status not in {"ready", "issues"}:
        raise ReportValidationError("review.status must be ready or issues")
    if outcome not in {"deliver", "edit", "revise"}:
        raise ReportValidationError("review.outcome must be deliver, edit, or revise")
    findings = review.get("findings") or []
    edits = review.get("edits") or []
    if not isinstance(findings, list) or not isinstance(edits, list):
        raise ReportValidationError("review.findings and review.edits must be lists")
    if any(not isinstance(item, Mapping) for item in findings):
        raise ReportValidationError("review.findings must contain objects")
    if any(not isinstance(item, Mapping) for item in edits):
        raise ReportValidationError("review.edits must contain objects")
    covered = review.get("covered_requirement_ids") or []
    if not isinstance(covered, list) or any(not isinstance(item, str) for item in covered):
        raise ReportValidationError("review.covered_requirement_ids must be a list of strings")
    if outcome == "deliver":
        if status != "ready" or edits:
            raise ReportValidationError("deliver review must be ready and contain no edits")
        if any(str(item.get("severity") or "").lower() == "blocking" for item in findings):
            raise ReportValidationError("ready review cannot contain blocking findings")
    if outcome == "edit":
        if status != "issues" or not edits:
            raise ReportValidationError("edit review must be issues with at least one edit")
    if outcome == "revise" and edits:
        raise ReportValidationError("revise review cannot carry local edits; return them separately after revision")
    inputs_digest = payload.get("inputs_digest")
    candidate_sha = payload.get("reviewed_candidate_sha256")
    if not isinstance(inputs_digest, str) or not inputs_digest:
        raise ReportValidationError("integration review must echo inputs_digest")
    if not isinstance(candidate_sha, str) or not candidate_sha:
        raise ReportValidationError("integration review must echo reviewed_candidate_sha256")
    return {
        "inputs_digest": inputs_digest,
        "reviewed_candidate_sha256": candidate_sha,
        "review": {
            "status": status,
            "outcome": outcome,
            "findings": [dict(item) for item in findings],
            "edits": [dict(item) for item in edits],
            "covered_requirement_ids": covered,
        },
    }


def _write_review_record(ledger: ReportLedger, record: dict[str, Any]) -> None:
    path = ledger.paths.review_file(str(record["review_id"]))
    ledger.paths.reviews.mkdir(parents=True, exist_ok=True)
    report_store.write_json_atomic(path, record)
    record["path"] = str(path)
    record["virtual_path"] = ledger.paths.virtual(path)


def _finalize_integration_review(
    ledger: ReportLedger,
    *,
    candidate: Mapping[str, Any],
    review: dict[str, Any],
    artifact_adapter: SPArtifactAdapter,
    context: HandlerContext,
    action: SPAction,
    delegate_entry: StackMemoryEntry,
) -> tuple[dict[str, Any], Any]:
    candidate_path = Path(str(candidate.get("path") or ""))
    try:
        content = report_store.read_text(candidate_path)
    except OSError as exc:
        raise ReportValidationError(f"candidate file is unreadable: {exc}") from exc
    if report_store.sha256_text(content) != str(candidate.get("sha256") or ""):
        raise ReportValidationError("candidate content hash does not match the ledger")
    final_reports = ledger.payload.get("final_reports") if isinstance(ledger.payload.get("final_reports"), list) else []
    for item in final_reports:
        if isinstance(item, dict) and item.get("status") == "current":
            item["status"] = "superseded"
            item["is_current"] = False
            item["superseded_reason"] = "replaced by a newer reviewed final"
            item["superseded_at"] = utc_now_iso()
    versions = [int(item.get("version") or 0) for item in final_reports if isinstance(item, Mapping)]
    version = max(versions, default=0) + 1
    final_path = ledger.paths.final_file(version)
    from deerflow.sp.report.citation_display import render_final_citations

    content, citation_numbering = render_final_citations(content, candidate.get("source_table") or [])
    final_sha256 = report_store.sha256_text(content)
    report_store.write_text_atomic(final_path, content)
    if report_store.sha256_text(report_store.read_text(final_path)) != final_sha256:
        raise ReportValidationError("final report file verification failed")
    virtual_path = ledger.paths.virtual(final_path)
    artifact = artifact_adapter.register_existing_artifact(
        virtual_path,
        artifact_type="final_report",
        state=context.state,
        thread_id=context.thread_id,
        run_id=context.run_id,
        created_by="writer" if review.get("review_origin") == "programmatic_local_edit" else "outline",
        stage=action.stage,
        source_entry_id=delegate_entry.id,
        summary=f"Program-checked local edit v{version}" if review.get("review_origin") == "programmatic_local_edit" else f"Reviewed final report v{version}",
        metadata={
            "report_id": ledger.paths.report_id,
            "candidate_id": candidate.get("candidate_id"),
            "review_id": review.get("review_id"),
            **({"review_origin": "programmatic_local_edit", "semantic_review_performed": False} if review.get("review_origin") == "programmatic_local_edit" else {}),
            "inputs_digest": review.get("inputs_digest"),
            "tree_version": candidate.get("tree_version"),
            "citation_numbering": citation_numbering,
            "reviewed_candidate_sha256": candidate.get("sha256"),
        },
    )
    final_record = {
        "version": version,
        "status": "current",
        "is_current": True,
        "path": str(final_path),
        "virtual_path": virtual_path,
        "sha256": final_sha256,
        "chars": len(content),
        "citation_numbering": citation_numbering,
        "reviewed_candidate_sha256": candidate.get("sha256"),
        "candidate_id": candidate.get("candidate_id"),
        "review_id": review.get("review_id"),
        "inputs_digest": review.get("inputs_digest"),
        "base_digest": review.get("base_digest"),
        "tree_version": candidate.get("tree_version"),
        "created_at": utc_now_iso(),
        "artifact_id": artifact.metadata.artifact_id,
    }
    if review.get("length") is not None:
        final_record["length"] = review["length"]
    report_store.write_json_atomic(ledger.paths.final_manifest(version), final_record)
    final_reports.append(final_record)
    ledger.payload["final_reports"] = final_reports
    ledger.payload["final_report"] = final_record
    ledger.payload["candidate"] = dict(candidate)
    candidate_record = ledger.payload["candidate"]
    candidate_record["status"] = "finalized"
    ledger.payload["review"] = review
    return final_record, artifact


def _integration_review_technical_reason(result: SPSubagentResult) -> str | None:
    error = str(result.error or "").strip()
    if error:
        return error
    stop_reason = str(result.stop_reason or "").strip()
    if stop_reason in {"token_capped", "turn_capped", "loop_capped"}:
        return f"execution stopped by {stop_reason}"
    finish_reason = str(result.finish_reason or "").strip()
    has_artifact = bool(result.artifact_content) or bool(result.artifact_metadata.get("created_paths"))
    if finish_reason == "length" and not has_artifact:
        return "finish_reason=length without a usable review artifact"
    completion_status = str(result.completion_status or result.artifact_metadata.get("completion_status") or "").strip().lower()
    if completion_status and completion_status != "complete" and not has_artifact:
        return f"completion_status={completion_status} without a usable review artifact"
    return None


def _mark_acceptance_review_completed(ledger: ReportLedger, review_id: str) -> None:
    """Mark a completed review without re-counting a retry of the same review."""
    from deerflow.sp.report import acceptance as report_acceptance

    acceptance = report_acceptance.acceptance_state(ledger)
    if str(acceptance.get("last_review_id") or "") != review_id:
        acceptance["review_count"] = int(acceptance.get("review_count") or 0) + 1
    acceptance["last_review_id"] = review_id
    acceptance["status"] = "review_completed"
    acceptance["pending_action_id"] = None
    acceptance["retry_kind"] = None


def _accept_integrate_review_locked(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
    *,
    artifact_adapter: SPArtifactAdapter,
    delegate_entry: StackMemoryEntry,
    paths: report_store.ReportPaths,
) -> HandlerResult:
    ledger = ReportLedger.load(paths)
    technical_reason = _integration_review_technical_reason(result)
    if technical_reason is not None:
        from deerflow.sp.report import acceptance as report_acceptance

        acceptance = report_acceptance.acceptance_state(ledger)
        acceptance["status"] = "technical_failed"
        acceptance["retry_kind"] = "review"
        acceptance["technical_failure_count"] = int(acceptance.get("technical_failure_count") or 0) + 1
        ledger.save()
        return _rejection(
            action,
            context,
            "Integration review technical abort before business parsing: " + technical_reason,
            reason="integration_review_technical_abort",
            stop_reason=result.stop_reason,
            finish_reason=result.finish_reason,
            completion_status=result.completion_status,
            technical=True,
        )
    candidate = ledger.payload.get("candidate")
    if not isinstance(candidate, Mapping):
        return _rejection(action, context, "Integration review rejected: no current assembly candidate.", reason="review_candidate_missing")
    if candidate.get("status") not in report_assembly.ACTIVE_CANDIDATE_STATUSES:
        return _rejection(action, context, f"Integration review rejected: candidate is {candidate.get('status')}.", reason="review_candidate_not_current")
    try:
        parsed = _parse_integration_review(result)
    except ReportValidationError as exc:
        return _rejection(action, context, f"Integration review rejected: {exc}", reason="invalid_integration_review")
    if parsed["inputs_digest"] != candidate.get("inputs_digest"):
        return _rejection(
            action,
            context,
            "Integration review rejected: inputs_digest is stale; review the current candidate again.",
            reason="stale_review_digest",
        )
    if parsed["reviewed_candidate_sha256"] != candidate.get("sha256"):
        return _rejection(
            action,
            context,
            "Integration review rejected: reviewed_candidate_sha256 does not match the current candidate.",
            reason="stale_review_candidate",
        )
    try:
        report_assembly.candidate_file_content(candidate)
        if report_assembly.base_inputs_digest(ledger) != candidate.get("base_digest"):
            raise ReportValidationError("candidate inputs changed after assembly")
    except ReportValidationError as exc:
        return _rejection(action, context, f"Integration review rejected: {exc}", reason="stale_review_inputs")
    review_body = parsed["review"]
    from deerflow.sp.report.length import candidate_length, length_finding

    length_measurement = candidate_length(ledger, candidate)
    host_length_finding = None
    original_content_blocking = any(f.get("severity") == "blocking" for f in review_body["findings"])
    if length_measurement is not None:
        finding = length_finding(length_measurement)
        if finding is not None:
            host_length_finding = finding
            review_body["findings"].append(finding)
            review_body["status"] = "issues"
            review_body["outcome"] = "revise"
            review_body["edits"] = []
    if str(task.metadata.get("report_acceptance_origin") or action.metadata.get("report_acceptance_origin") or "") == "harness" and review_body["outcome"] == "edit":
        return _rejection(
            action,
            context,
            "Integration review rejected: fixed Harness acceptance supports ready/revise only; local edits require a revise cycle.",
            reason="invalid_integration_review",
        )
    reviews = ledger.payload.get("reviews") if isinstance(ledger.payload.get("reviews"), list) else []
    review_id = report_store.next_identifier("rv", [str(item.get("review_id")) for item in reviews if isinstance(item, Mapping)])
    review_record = {
        "review_id": review_id,
        "candidate_id": candidate.get("candidate_id"),
        "candidate_sha256": candidate.get("sha256"),
        "base_digest": candidate.get("base_digest"),
        "inputs_digest": parsed["inputs_digest"],
        "reviewed_candidate_sha256": parsed["reviewed_candidate_sha256"],
        "tree_version": candidate.get("tree_version"),
        "status": review_body["status"],
        "outcome": review_body["outcome"],
        "findings": review_body["findings"],
        "covered_requirement_ids": review_body["covered_requirement_ids"],
        "edits": review_body["edits"],
        "action_id": action.action_id,
        "created_at": utc_now_iso(),
    }
    if length_measurement is not None:
        review_record["length"] = length_measurement
        review_record["length_auto_revision"] = (ledger.payload.get("length_contract") or {}).get("length_auto_revision", True)
        review_record["host_length_finding"] = host_length_finding
        review_record["length_only_blocking"] = host_length_finding is not None and not original_content_blocking
    try:
        if review_body["edits"]:
            new_candidate = report_assembly.apply_edits(ledger, review_body["edits"])
            review_record["status"] = "edits_applied"
            review_record["result_candidate_id"] = new_candidate.get("candidate_id")
            _write_review_record(ledger, review_record)
            reviews.append(review_record)
            ledger.payload["reviews"] = reviews
            ledger.payload["review"] = review_record
            ledger.payload["outline_review_due"] = False
            ledger.save()
            observe_content = json.dumps(
                {
                    "report_id": ledger.paths.report_id,
                    "review_id": review_id,
                    "candidate_id": new_candidate.get("candidate_id"),
                    "status": "edits_applied",
                    "pending_review": True,
                    "edits_applied": len(review_body["edits"]),
                    "next_action": "delegate_outline_integrate_review",
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
            entry = context.stack.append_observe(
                observe_content,
                actor="outline",
                thread_id=context.thread_id,
                run_id=context.run_id,
                stage=action.stage,
                priority="high",
                metadata={"action_id": action.action_id, "target_agent": "outline", "report_task": "integrate_review", "completion_status": "partial"},
            )
            return HandlerResult(
                next_step="continue",
                state_update={"sp_active_delegate_id": None, "sp_current_stage": action.stage or "verification"},
                memory_entries=[delegate_entry, entry],
                idempotency_key=action.idempotency_key,
                run_events=[
                    make_sp_event("sp.delegate.completed", action_id=action.action_id, run_id=context.run_id, target_agent="outline", completion_status="partial"),
                    make_sp_event(
                        "sp.report.integration_edits_applied",
                        action_id=action.action_id,
                        run_id=context.run_id,
                        report_id=ledger.paths.report_id,
                        review_id=review_id,
                        candidate_id=new_candidate.get("candidate_id"),
                    ),
                ],
            )
        if review_body["status"] != "ready" or review_body["outcome"] != "deliver":
            report_assembly.invalidate_review(ledger, "integration review reported issues")
            _write_review_record(ledger, review_record)
            reviews.append(review_record)
            ledger.payload["reviews"] = reviews
            ledger.payload["review"] = review_record
            ledger.payload["outline_review_due"] = False
            _mark_acceptance_review_completed(ledger, review_id)
            ledger.save()
            entry = context.stack.append_observe(
                json.dumps(
                    {
                        "report_id": ledger.paths.report_id,
                        "review_id": review_id,
                        "status": review_body["status"],
                        "outcome": review_body["outcome"],
                        "blocking_findings": sum(1 for item in review_body["findings"] if str(item.get("severity") or "").lower() == "blocking"),
                        "next_action": "revise",
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                actor="outline",
                thread_id=context.thread_id,
                run_id=context.run_id,
                stage=action.stage,
                priority="high",
                metadata={"action_id": action.action_id, "target_agent": "outline", "report_task": "integrate_review", "completion_status": "complete"},
            )
            return HandlerResult(
                next_step="continue",
                state_update={"sp_active_delegate_id": None, "sp_current_stage": action.stage or "revision"},
                memory_entries=[delegate_entry, entry],
                idempotency_key=action.idempotency_key,
                run_events=[
                    make_sp_event("sp.delegate.completed", action_id=action.action_id, run_id=context.run_id, target_agent="outline", completion_status="complete"),
                    make_sp_event("sp.report.integration_review_issues", action_id=action.action_id, run_id=context.run_id, report_id=ledger.paths.report_id, review_id=review_id),
                ],
            )
        _write_review_record(ledger, review_record)
        final_record, artifact = _finalize_integration_review(
            ledger,
            candidate=candidate,
            review=review_record,
            artifact_adapter=artifact_adapter,
            context=context,
            action=action,
            delegate_entry=delegate_entry,
        )
        reviews.append(review_record)
        ledger.payload["reviews"] = reviews
        ledger.payload["outline_review_due"] = False
        _mark_acceptance_review_completed(ledger, review_id)
        ledger.save()
    except (ReportValidationError, OSError, ValueError) as exc:
        return _rejection(action, context, f"Integration review could not be applied: {exc}", reason="integration_review_apply_failed")
    except Exception as exc:  # noqa: BLE001 - acceptance must fail closed
        return _rejection(action, context, f"Integration review acceptance failed: {type(exc).__name__}: {exc}", reason="integration_review_acceptance_failed")

    entry = context.stack.append_observe(
        json.dumps(
            {
                "report_id": ledger.paths.report_id,
                "review_id": review_id,
                "candidate_id": candidate.get("candidate_id"),
                "final_report": final_record.get("virtual_path"),
                "inputs_digest": final_record.get("inputs_digest"),
                "status": "ready",
                "next_action": "sp_finish",
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        actor="outline",
        thread_id=context.thread_id,
        run_id=context.run_id,
        stage=action.stage,
        priority="high",
        result_ref=artifact.metadata.artifact_id,
        metadata={
            "action_id": action.action_id,
            "target_agent": "outline",
            "report_task": "integrate_review",
            "completion_status": "complete",
            "final_report": True,
            "review_id": review_id,
        },
    )
    state_update = _artifact_state_update(artifact.state_update)
    state_update.update({"sp_active_delegate_id": None, "sp_current_stage": action.stage or "verification"})
    return HandlerResult(
        next_step="continue",
        state_update=state_update,
        memory_entries=[delegate_entry, entry],
        artifact_refs=state_update.get("sp_current_artifact_refs") or {},
        idempotency_key=action.idempotency_key,
        run_events=[
            make_sp_event("sp.delegate.completed", action_id=action.action_id, run_id=context.run_id, target_agent="outline", completion_status="complete"),
            make_sp_event(
                "sp.report.integration_review_ready",
                action_id=action.action_id,
                run_id=context.run_id,
                report_id=ledger.paths.report_id,
                review_id=review_id,
                final_report=final_record.get("virtual_path"),
            ),
            make_sp_event(
                "sp.artifact.created",
                action_id=action.action_id,
                run_id=context.run_id,
                artifact_id=artifact.metadata.artifact_id,
                artifact_type="final_report",
                virtual_path=artifact.metadata.virtual_path,
            ),
        ],
    )


def _accept_writer(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
    *,
    artifact_adapter: SPArtifactAdapter,
    delegate_entry: StackMemoryEntry,
) -> HandlerResult:
    context_info = active_report_required(context.state)
    paths = _paths_for_context(context_info)
    with report_store.report_lock(paths):
        return _accept_writer_locked(
            action,
            context,
            result,
            task,
            artifact_adapter=artifact_adapter,
            delegate_entry=delegate_entry,
        )


def _writer_repeats_node_title(content: str, basis: Mapping[str, Any]) -> bool:
    """Detect only the exact Outline-owned heading duplicated by a draft."""
    node_spec = basis.get("node_spec") if isinstance(basis.get("node_spec"), Mapping) else {}
    title = " ".join(str(node_spec.get("title") or "").split())
    if not title:
        return False
    first_line = next((line.strip() for line in content.splitlines() if line.strip()), "")
    if not first_line.startswith("#"):
        return False
    heading = " ".join(first_line.lstrip("#").strip().split())
    return bool(heading) and heading == title


def _accept_writer_locked(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
    *,
    artifact_adapter: SPArtifactAdapter,
    delegate_entry: StackMemoryEntry,
) -> HandlerResult:
    ledger = ledger_for_state(context.state)
    key = str(task.metadata.get("report_write_key") or "")
    node_id = str(task.metadata.get("report_node_id") or "")
    draft_id = str(task.metadata.get("report_draft_id") or "")
    virtual_path = str(task.metadata.get("report_draft_path") or "")
    basis = task.metadata.get("report_draft_basis") if isinstance(task.metadata.get("report_draft_basis"), Mapping) else {}
    if not key or not node_id or not draft_id or not virtual_path:
        return _rejection(action, context, "Writer delegation is missing host draft identity.", reason="writer_binding_missing")
    feedback_items = result.artifact_metadata.get("node_feedback")
    try:
        host_path = ledger.paths.draft_file(node_id, draft_id)
        draft_exists = host_path.exists()
        completion_status = str(result.completion_status or result.artifact_metadata.get("completion_status") or "complete").strip().lower()
        stop_reason = str(result.stop_reason or "").strip() or None
        finish_reason = str(result.finish_reason or "").strip() or None
        technical_reason = stop_reason
        if technical_reason is None and finish_reason == "length" and completion_status != "complete" and (draft_exists or not feedback_items):
            technical_reason = "output_length"
        if technical_reason is not None:
            error = (
                "Writer technical abort: "
                f"stop_reason={stop_reason or 'none'}, "
                f"finish_reason={finish_reason or 'none'}, "
                f"completion_status={completion_status}, "
                f"draft_exists={draft_exists}; "
                "no node_feedback is required for this technical result and the draft was not accepted."
            )
            if stop_reason == "token_capped":
                error += (
                    " stop_reason=token_capped means the subagent's cumulative token budget for this "
                    "delegation was exhausted; it is not finish_reason=length and does not establish that "
                    "the body was too long. Content and scope decisions remain with Outline."
                )
            report_writing.fail_writer_attempt(ledger, key=key, action_id=action.action_id, error=error)
            ledger.save()
            return _rejection(
                action,
                context,
                error,
                reason="writer_technical_abort",
                stop_reason=stop_reason,
                finish_reason=finish_reason,
                completion_status=completion_status,
                draft_exists=draft_exists,
                technical=True,
            )
        declared_path = str(result.artifact_metadata.get("draft_path") or "").strip()
        if declared_path and declared_path != virtual_path:
            raise ReportValidationError("Writer returned a draft_path that does not match the host-assigned path")
        content = report_store.read_text(host_path) if draft_exists else ""
        # A usable assigned body completes the writing request. Evidence notes
        # or a model-declared partial status must not open a new feedback loop.
        # Keep the existing feedback-only path when no usable body was written.
        if feedback_items and not content.strip():
            if not isinstance(feedback_items, list):
                raise ReportValidationError("node_feedback must be a list")
            records = report_writing.record_writer_feedback(
                ledger,
                key=key,
                action_id=action.action_id,
                node_id=node_id,
                feedback_items=feedback_items,
            )
            ledger.save()
            observe_content = json.dumps(
                {
                    "report_id": ledger.paths.report_id,
                    "write_key": key,
                    "node_id": node_id,
                    "draft_accepted": False,
                    "feedback": [{"feedback_id": item["feedback_id"], "kind": item["kind"]} for item in records],
                    "next_action": "delegate_outline",
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
            entry = context.stack.append_observe(
                observe_content,
                actor="writer",
                thread_id=context.thread_id,
                run_id=context.run_id,
                stage=action.stage,
                priority="high",
                metadata={
                    "action_id": action.action_id,
                    "target_agent": "reporter",
                    "completion_status": "partial",
                    "report_id": ledger.paths.report_id,
                    "report_role": "writer",
                    "report_write_key": key,
                },
            )
            return HandlerResult(
                next_step="continue",
                state_update={"sp_active_delegate_id": None, "sp_current_stage": action.stage or "reporting"},
                memory_entries=[delegate_entry, entry],
                idempotency_key=action.idempotency_key,
                run_events=[
                    make_sp_event("sp.delegate.completed", action_id=action.action_id, run_id=context.run_id, target_agent="reporter", completion_status="partial"),
                    make_sp_event("sp.report.node_feedback_recorded", action_id=action.action_id, run_id=context.run_id, report_id=ledger.paths.report_id, write_key=key, feedback_ids=[item["feedback_id"] for item in records]),
                ],
            )

        if not draft_exists:
            raise ReportValidationError(f"Writer did not create the host-assigned draft: {virtual_path}")
        if not content.strip():
            raise ReportValidationError("Writer draft is empty")
        if _writer_repeats_node_title(content, basis):
            error = "Writer draft repeats the Outline-owned node title; the host generates that heading. Write only the node body without the node title."
            report_writing.fail_writer_attempt(ledger, key=key, action_id=action.action_id, error=error)
            ledger.save()
            return _rejection(
                action,
                context,
                error,
                reason="writer_duplicate_heading",
                draft_exists=True,
            )
        if len(content) > 2_000_000:
            raise ReportValidationError("Writer draft exceeds the P2 draft size bound")
        artifact = artifact_adapter.register_existing_artifact(
            virtual_path,
            artifact_type="node_draft",
            state=context.state,
            thread_id=context.thread_id,
            run_id=context.run_id,
            created_by="writer",
            stage=action.stage,
            source_entry_id=delegate_entry.id,
            summary=f"Node draft {draft_id} for {node_id}",
            metadata={
                "report_id": ledger.paths.report_id,
                "write_key": key,
                "node_id": node_id,
                "draft_id": draft_id,
                "report_delegate_action_id": action.action_id,
            },
        )
        draft = report_writing.accept_draft(
            ledger,
            key=key,
            action_id=action.action_id,
            node_id=node_id,
            draft_id=draft_id,
            virtual_path=virtual_path,
            host_path=str(host_path),
            content=content,
            basis=basis,
            feedback_wanted=bool(report_writing.require_write_request(ledger, key).get("feedback_wanted")),
        )
        report_assembly.invalidate_review(ledger, "accepted draft changed")
        ledger.save()
    except ReportValidationError as exc:
        report_writing.fail_writer_attempt(ledger, key=key, action_id=action.action_id, error=str(exc))
        try:
            ledger.save()
        except Exception:  # noqa: BLE001 - preserve the rejection
            pass
        return _rejection(action, context, f"Writer result rejected: {exc}", reason="invalid_writer_result")
    except Exception as exc:  # noqa: BLE001 - persistence boundary must surface a technical fault
        report_writing.fail_writer_attempt(ledger, key=key, action_id=action.action_id, error=f"{type(exc).__name__}: {exc}")
        try:
            ledger.save()
        except Exception:  # noqa: BLE001 - preserve the original fault
            pass
        return _rejection(action, context, f"Writer acceptance failed: {type(exc).__name__}: {exc}", reason="writer_acceptance_failed")

    observe_content = json.dumps(
        {
            "report_id": ledger.paths.report_id,
            "write_key": key,
            "node_id": node_id,
            "draft_id": draft["draft_id"],
            "draft_path": draft["virtual_path"],
            "review_required": bool(draft.get("review_status") == "open"),
            "writes_pending": list(ledger.payload.get("writes_pending") or []),
            "next_action": "delegate_outline" if draft.get("review_status") == "open" else "continue",
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    entry = context.stack.append_observe(
        observe_content,
        actor="writer",
        thread_id=context.thread_id,
        run_id=context.run_id,
        stage=action.stage,
        priority="high" if draft.get("review_status") == "open" else action.priority,
        result_ref=artifact.metadata.artifact_id,
        metadata={
            "action_id": action.action_id,
            "target_agent": "reporter",
            "completion_status": "complete",
            "report_id": ledger.paths.report_id,
            "report_role": "writer",
            "report_write_key": key,
            "draft_id": draft["draft_id"],
            "draft_review_due": draft.get("review_status") == "open",
        },
    )
    state_update = _artifact_state_update(artifact.state_update)
    state_update.update({"sp_active_delegate_id": None, "sp_current_stage": action.stage or "reporting"})
    return HandlerResult(
        next_step="continue",
        state_update=state_update,
        memory_entries=[delegate_entry, entry],
        artifact_refs=state_update.get("sp_current_artifact_refs") or {},
        idempotency_key=action.idempotency_key,
        run_events=[
            make_sp_event("sp.delegate.completed", action_id=action.action_id, run_id=context.run_id, target_agent="reporter", completion_status="complete"),
            make_sp_event(
                "sp.report.draft_accepted",
                action_id=action.action_id,
                run_id=context.run_id,
                report_id=ledger.paths.report_id,
                write_key=key,
                node_id=node_id,
                draft_id=draft["draft_id"],
                review_required=draft.get("review_status") == "open",
            ),
            make_sp_event("sp.artifact.created", action_id=action.action_id, run_id=context.run_id, artifact_id=artifact.metadata.artifact_id, artifact_type="node_draft", virtual_path=artifact.metadata.virtual_path),
        ],
    )


def _accept_outline(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
    *,
    artifact_adapter: SPArtifactAdapter,
    delegate_entry: StackMemoryEntry,
) -> HandlerResult:
    context_info = active_report_required(context.state)
    paths = _paths_for_context(context_info)
    with report_store.report_lock(paths):
        return _accept_outline_locked(
            action,
            context,
            result,
            task,
            artifact_adapter=artifact_adapter,
            delegate_entry=delegate_entry,
        )


def _outline_delivery_text(task: SPSubagentTask) -> str | None:
    path = Path(str(task.metadata.get("outline_delivery_path") or ""))
    if not str(path) or not path.is_file():
        return None
    try:
        return report_store.read_text(path)
    except OSError:
        return None


def _outline_payload(result: SPSubagentResult, task: SPSubagentTask) -> tuple[dict[str, Any], str | None]:
    metadata = result.artifact_metadata if isinstance(result.artifact_metadata, Mapping) else {}
    file_text = _outline_delivery_text(task)
    declared_file = str(metadata.get("delivery_mode") or "").strip().lower() == "file" or bool(metadata.get("tree_path")) or bool(metadata.get("created_paths"))
    required_file = bool(task.metadata.get("outline_delivery_required"))
    if required_file and file_text is None:
        if result.artifact_content:
            raise ReportValidationError("Outline retry requires file delivery, but the response returned inline content and no host-assigned delivery file was created")
        raise ReportValidationError("Outline retry requires file delivery, but no host-assigned delivery file was created")
    if required_file and file_text is not None and not file_text.strip():
        raise ReportValidationError("Outline delivery file is empty; no complete tree was written")
    if declared_file:
        if file_text is None:
            raise ReportValidationError("Outline declared file delivery but did not create the host-assigned tree file")
        return report_tree.parse_tree_payload(file_text), file_text
    if file_text is not None and (required_file or not result.artifact_content):
        return report_tree.parse_tree_payload(file_text), file_text
    return report_tree.parse_tree_payload(result.artifact_content), None


def _accept_outline_locked(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
    *,
    artifact_adapter: SPArtifactAdapter,
    delegate_entry: StackMemoryEntry,
) -> HandlerResult:
    ledger = ledger_for_state(context.state)
    if ledger.action(action.action_id) is not None and ledger.action(action.action_id).get("status") == "completed":
        return _replay_result(action, context, "outline", ledger.action(action.action_id))
    execution_stop = str(result.stop_reason or "").strip() or None
    recover_delivered_file = execution_stop == "token_capped" and _outline_delivery_text(task) is not None
    if execution_stop in {"token_capped", "turn_capped", "loop_capped", "tool_argument_repair_failed"} and not recover_delivered_file:
        file_text = _outline_delivery_text(task)
        if file_text is not None:
            source_text = file_text
            source_kind = "delivery_file"
        elif result.artifact_content is not None:
            source_text = result.artifact_content
            source_kind = "artifact_content"
        else:
            source_text = result.result
            source_kind = "result"
        completion_status = str(result.completion_status or result.artifact_metadata.get("completion_status") or "partial").strip().lower()
        error = (
            f"Outline technical abort before acceptance: stop_reason={execution_stop}, finish_reason={result.finish_reason or 'none'}, completion_status={completion_status}; no tree, write request, or planning disposition was committed."
        )
        if execution_stop == "token_capped":
            error += (
                " stop_reason=token_capped means the subagent's cumulative token budget for this "
                "delegation was exhausted; it is not finish_reason=length and does not establish that "
                "the plan or body was too large. Content and scope decisions remain with Outline."
            )
        rejected = _store_rejected_outline(
            ledger,
            action,
            result,
            error,
            source_text=source_text,
            source_kind=source_kind,
        )
        if rejected:
            error += f" rejected_candidate: {rejected['virtual_path']}"
        else:
            diagnostic = str(source_text or "").strip()[:500]
            error += " No tree candidate was produced; the diagnostic text is retained in this event only. Do not treat it as a tree to repair; retry the planning work from the requirements and accepted baseline."
            if diagnostic:
                error += f" Diagnostic: {diagnostic}"
        if (
            str(task.metadata.get("report_acceptance_origin") or action.metadata.get("report_acceptance_origin") or "") == "harness"
            and str(task.metadata.get("report_task") or action.metadata.get("report_task") or "").strip().lower() == "revise"
        ):
            from deerflow.sp.report import acceptance as report_acceptance

            acceptance = report_acceptance.acceptance_state(ledger)
            acceptance["status"] = "technical_failed"
            acceptance["retry_kind"] = "revise"
            acceptance["technical_failure_count"] = int(acceptance.get("technical_failure_count") or 0) + 1
            ledger.save()
        return _rejection(
            action,
            context,
            error,
            reason="outline_technical_abort",
            stop_reason=execution_stop,
            finish_reason=result.finish_reason,
            completion_status=completion_status,
            technical=True,
        )
    committed = ledger
    source_text: str | None = None
    try:
        # Validate and apply against a private working copy.  The committed
        # ledger is only replaced after every business mutation succeeds.
        # Scope: this isolates business-validation rejection; commit_tree still
        # writes/saves internally, so this is not a cross-file/artifact
        # transaction guarantee.
        working = ReportLedger.load(ledger.paths)
        if recover_delivered_file:
            # A token cap can fire after the complete host-assigned tree file
            # was written.  Recover only that exact file, then run the normal
            # parser, tree validation, disposition, and write-request paths.
            # The original stop reason remains recorded on the accepted tree.
            source_text = _outline_delivery_text(task)
            if source_text is None:
                raise ReportValidationError("token-capped Outline recovery requires the current delegation's host-assigned tree file")
            payload = report_tree.parse_tree_payload(source_text)
        else:
            payload, source_text = _outline_payload(result, task)
        if payload.get("citation_map"):
            raise ReportValidationError("citation_map is not supported; use canonical [S<n>] citation markers in node constraints and drafts")
        tree = report_tree.validate_tree_with_diagnostics(payload, working)
        from deerflow.sp.report.submit_outline import validate_required_research_registration

        validate_required_research_registration(tree, working, required=bool(task.metadata.get("report_supplementary_registration_required")))
        tree.pop("budget_patch_base", None)
        if recover_delivered_file:
            tree = dict(tree)
            tree["accepted_with_stop_reason"] = execution_stop
        user_decisions = working.apply_user_decisions(tree.get("user_decisions") or [])
        gap_outcomes = working.apply_gap_outcomes(tree.get("gap_outcomes") or [])
        if working.has_any_returned_gap_research():
            active = [
                str(gap.get("gap_id"))
                for gap in working.gaps()
                if (str(gap.get("status") or "") in {"awaiting_outline", "in_flight"} or (str(gap.get("status") or "") == "open" and working.has_returned_research(str(gap.get("gap_id") or ""))))
                and int(gap.get("additional_rounds") or 0) <= 0
            ]
            if active:
                raise ReportValidationError("fixed research round has returned; final Outline must resolve, mark optional targets not_needed, or leave a hard requirement awaiting_user. Active gaps remain: " + ", ".join(sorted(active)))
        fingerprints = report_tree.node_fingerprints(tree)
        feedback_disposed = report_writing.apply_feedback_dispositions(working, tree)
        draft_disposed = report_writing.apply_draft_dispositions(working, tree, fingerprints)
        write_requests = report_writing.apply_write_requests(working, tree)
        candidate, version, tree_path = report_tree.write_tree_candidate(tree, working)
        artifact = artifact_adapter.write_text_artifact(
            json.dumps(candidate, ensure_ascii=False, indent=2),
            artifact_type="outline",
            state=context.state,
            thread_id=context.thread_id,
            run_id=context.run_id,
            created_by="outline",
            stage=action.stage,
            source_entry_id=delegate_entry.id,
            filename_hint=f"report-{working.paths.report_id}-outline-v{version}.json",
            summary=f"Report outline v{version}: {candidate.get('report_title')}",
            metadata={
                "report_id": working.paths.report_id,
                "tree_version": version,
                "tree_path": str(tree_path),
                "report_delegate_action_id": action.action_id,
            },
        )
        report_tree.commit_tree(candidate, version=version, path=tree_path, ledger=working)
        report_assembly.invalidate_review(working, "accepted tree changed")
        working.payload.pop("rejected_outline", None)
        if (
            str(task.metadata.get("report_acceptance_origin") or action.metadata.get("report_acceptance_origin") or "") == "harness"
            and str(task.metadata.get("report_task") or action.metadata.get("report_task") or "").strip().lower() == "revise"
        ):
            from deerflow.sp.report import acceptance as report_acceptance

            acceptance = report_acceptance.acceptance_state(working)
            acceptance["status"] = "revision_complete"
            acceptance["content_revision_used"] = True
            acceptance["pending_action_id"] = None
            acceptance["retry_kind"] = None
        working.save()
        ledger = working
    except ReportValidationError as exc:
        candidate_source = source_text
        candidate_kind = "delivery_file" if candidate_source is not None else "result"
        if candidate_source is None:
            delivery_path = Path(str(task.metadata.get("outline_delivery_path") or ""))
            if str(delivery_path) and delivery_path.is_file():
                try:
                    candidate_source = report_store.read_text(delivery_path)
                    candidate_kind = "delivery_file"
                except OSError:
                    candidate_source = None
            elif result.artifact_content is not None:
                candidate_source = result.artifact_content
                candidate_kind = "artifact_content"
        rejected = _store_rejected_outline(
            committed,
            action,
            result,
            str(exc),
            source_text=candidate_source,
            source_kind=candidate_kind,
        )
        detail = f"Outline result rejected: {exc}"
        if execution_stop:
            detail += f"\nExecution stop reason: stop_reason={execution_stop}"
        detail += f"\nfinish_reason={result.finish_reason or 'none'}"
        if execution_stop == "token_capped":
            detail += "\nstop_reason=token_capped means the report Outline cumulative token budget was exhausted."
        if recover_delivered_file:
            detail += (
                "\nThe current delegation's delivery file was checked as recovery progress but failed strict tree validation; no tree was accepted. Retry only this same Outline with the accepted baseline and the rejected candidate path."
            )
        if result.finish_reason == "length":
            if rejected:
                detail += f"\nfinish_reason=length: output was truncated; the partial candidate was retained at {rejected['virtual_path']}."
            else:
                detail += "\nfinish_reason=length: output was truncated before a candidate was formed; no candidate was retained."
        if rejected:
            detail += f"\nrejected_candidate: {rejected['virtual_path']}\nRead the rejected candidate and correct that same tree; do not replace the schema, drop planned nodes, or move evidence preparation to Writer."
        else:
            detail += "\nNo tree candidate was available; no candidate was retained."
        state_update = {"sp_active_delegate_id": None}
        if rejected:
            state_update["sp_report_protocol_error"] = {
                "reason": "invalid_report_tree",
                "rejected_candidate": rejected["virtual_path"],
                "errors": str(exc),
                "outline_delivery_required": True,
            }
        else:
            state_update["sp_report_protocol_error"] = {
                "reason": "invalid_report_tree",
                "errors": str(exc),
                "outline_delivery_required": True,
            }
        return _rejection(action, context, detail, reason="invalid_report_tree", state_update=state_update)
    except Exception as exc:  # noqa: BLE001 - persistence boundary must surface a technical fault
        return _rejection(action, context, f"Report outline acceptance failed: {type(exc).__name__}: {exc}", reason="report_outline_acceptance_failed")

    gap_summary = [{"gap_id": gap.get("gap_id"), "status": gap.get("status"), "rounds": gap.get("rounds"), "next_action": gap_next_action(gap)} for gap in ledger.gaps() if gap.get("status") not in {"resolved", "not_needed"}]
    observe_content = json.dumps(
        {
            "report_id": ledger.paths.report_id,
            "tree_version": version,
            "tree_path": artifact.metadata.virtual_path,
            "nodes": [node.get("node_id") for node in candidate.get("nodes") or []],
            "gap_outcomes": gap_outcomes,
            "user_decisions": user_decisions,
            "feedback_disposed": feedback_disposed,
            "draft_disposed": draft_disposed,
            "write_requests": write_requests,
            "open_gaps": gap_summary,
            "material_catalog_path": ledger.paths.virtual(ledger.paths.catalog),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    observe_entry = context.stack.append_observe(
        observe_content,
        actor="outline",
        thread_id=context.thread_id,
        run_id=context.run_id,
        stage=action.stage,
        priority=action.priority,
        result_ref=artifact.metadata.artifact_id,
        metadata={
            "action_id": action.action_id,
            "target_agent": "outline",
            "completion_status": "complete",
            "report_id": ledger.paths.report_id,
            "tree_version": version,
            "report_role": "outline",
        },
    )
    state_update = _artifact_state_update(artifact.state_update)
    state_update.update({"sp_active_delegate_id": None, "sp_current_stage": action.stage or "planning", "sp_report_protocol_error": None})
    return HandlerResult(
        next_step="continue",
        state_update=state_update,
        memory_entries=[delegate_entry, observe_entry],
        artifact_refs=state_update.get("sp_current_artifact_refs") or {},
        idempotency_key=action.idempotency_key,
        run_events=[
            make_sp_event("sp.delegate.completed", action_id=action.action_id, run_id=context.run_id, target_agent="outline", completion_status="complete"),
            make_sp_event(
                "sp.report.outline_accepted",
                action_id=action.action_id,
                run_id=context.run_id,
                report_id=ledger.paths.report_id,
                tree_version=version,
                artifact_id=artifact.metadata.artifact_id,
                accepted_with_stop_reason=execution_stop if recover_delivered_file else None,
            ),
            make_sp_event("sp.artifact.created", action_id=action.action_id, run_id=context.run_id, artifact_id=artifact.metadata.artifact_id, artifact_type="outline", virtual_path=artifact.metadata.virtual_path),
        ],
    )


def _accept_research(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
    *,
    artifact_adapter: SPArtifactAdapter,
    delegate_entry: StackMemoryEntry,
) -> HandlerResult:
    context_info = active_report_required(context.state)
    paths = _paths_for_context(context_info)
    with report_store.report_lock(paths):
        return _accept_research_locked(
            action,
            context,
            result,
            task,
            artifact_adapter=artifact_adapter,
            delegate_entry=delegate_entry,
        )


def _accept_research_locked(
    action: SPAction,
    context: HandlerContext,
    result: SPSubagentResult,
    task: SPSubagentTask,
    *,
    artifact_adapter: SPArtifactAdapter,
    delegate_entry: StackMemoryEntry,
) -> HandlerResult:
    ledger = ledger_for_state(context.state)
    previous = ledger.action(action.action_id)
    if previous is not None and previous.get("status") == "completed":
        return _replay_result(action, context, "researcher", previous)
    summary = result.artifact_content if isinstance(result.artifact_content, str) else None
    from deerflow.sp.report.research_delivery import delivery_issues, is_markdown_research

    if is_markdown_research(task):
        issues = list(result.artifact_metadata.get("research_delivery_issues") or [])
        issues.extend(delivery_issues(summary or "", {str(item.get("source_id")) for item in ledger.materials()}))
        if issues:
            report_store.write_text_atomic(ledger.paths.summary_file(action.action_id).parent / "diagnostics/rejected.md", summary or "")
            ledger.fail_research_action(action.action_id, "; ".join(dict.fromkeys(issues)))
            ledger.save()
            return _rejection(
                action,
                context,
                (
                    "Pre-research summary delivery failed ("
                    + (
                        "one tool-free continuation attempted"
                        if result.artifact_metadata.get("output_continuation_attempted")
                        else "one tool-free correction attempted"
                        if result.artifact_metadata.get("summary_repair_attempted")
                        else "no tool-free correction performed"
                    )
                    + "): "
                )
                + "; ".join(dict.fromkeys(issues))
                + ". This attempt is closed. Do not automatically re-dispatch research; retained materials remain available to Outline.",
                reason="invalid_pre_research_summary",
                technical=True,
            )
    from deerflow.sp.report.supplement_delivery import content_issues, is_supplement

    if is_supplement(task):
        problems = list(result.artifact_metadata.get("supplement_delivery_issues") or [])
        problems.extend(content_issues(summary or "", {str(item.get("source_id")) for item in ledger.materials()}))
        if problems:
            report_store.write_text_atomic(ledger.paths.summary_file(action.action_id).parent / "diagnostics/rejected.md", summary or "")
            ledger.fail_research_action(action.action_id, "; ".join(dict.fromkeys(problems)))
            ledger.save()
            return _rejection(
                action,
                context,
                (
                    "Supplementary summary delivery failed ("
                    + (
                        "one tool-free continuation attempted"
                        if result.artifact_metadata.get("output_continuation_attempted")
                        else "one tool-free correction attempted"
                        if result.artifact_metadata.get("supplement_repair_attempted")
                        else "no tool-free correction performed"
                    )
                    + "): "
                )
                + "; ".join(dict.fromkeys(problems))
                + "; this assigned attempt is closed. Do not repeat research automatically; retained materials remain available to Outline.",
                reason="invalid_supplement_summary",
                technical=True,
            )

    if not summary or not summary.strip():
        summary = result.result if isinstance(result.result, str) and result.result.strip() else None
    if not summary:
        ledger.fail_research_action(action.action_id, "Researcher returned no usable summary")
        ledger.save()
        return _rejection(
            action,
            context,
            "Report research returned no usable summary; this assigned attempt is closed. Do not re-dispatch it automatically; let Outline judge existing saved materials and only ask the user if a hard requirement remains unsupported.",
            reason="empty_research_summary",
        )
    try:
        declared_attempts = _validate_gap_attempts(result.artifact_metadata.get("gap_attempts"), ledger, task)
        host_executions = _validate_host_executions(result.artifact_metadata.get("host_tool_execution_records"))
        gap_attempts = _infer_missing_gap_attempts(
            declared_attempts or [],
            gap_ids=_normalize_report_gap_ids(task.metadata.get("report_gap_ids")),
            host_executions=host_executions,
            ledger=ledger,
            action_id=action.action_id,
            stop_reason=result.stop_reason,
        )
        summary_path = report_store.write_research_summary(ledger.paths, action.action_id, summary)
        if (is_markdown_research(task) or is_supplement(task)) and report_store.read_text(summary_path) != summary.rstrip() + "\n":
            raise report_store.ReportStoreError("Saved pre-research summary differs from the complete delivered body")
        artifact = artifact_adapter.write_text_artifact(
            summary,
            artifact_type="research_observation",
            state=context.state,
            thread_id=context.thread_id,
            run_id=context.run_id,
            created_by="researcher",
            stage=action.stage,
            source_entry_id=delegate_entry.id,
            filename_hint=f"report-{ledger.paths.report_id}-research-{action.action_id}.md",
            summary=f"Report research for {', '.join(str(item.get('gap_id')) for item in gap_attempts) or 'pre-research'}",
            metadata={
                "report_id": ledger.paths.report_id,
                "report_delegate_action_id": action.action_id,
                "summary_path": str(summary_path),
            },
        )
        research_action, changed = ledger.finish_research_action(
            action.action_id,
            gap_attempts=gap_attempts,
            summary_path=summary_path,
            artifact_id=artifact.metadata.artifact_id,
            host_tool_executions=host_executions,
        )
        ledger.save()
    except ReportValidationError as exc:
        _fail_action_quietly(context, action.action_id, str(exc))
        return _rejection(action, context, f"Research result rejected: {exc}", reason="invalid_research_result")
    except Exception as exc:  # noqa: BLE001 - persistence boundary must surface a technical fault
        _fail_action_quietly(context, action.action_id, f"{type(exc).__name__}: {exc}")
        return _rejection(action, context, f"Report research acceptance failed: {type(exc).__name__}: {exc}", reason="report_research_acceptance_failed")

    observe_content = json.dumps(
        {
            "report_id": ledger.paths.report_id,
            "action_id": action.action_id,
            "summary_path": artifact.metadata.virtual_path,
            "gap_attempts": changed,
            "next_action": "delegate_outline",
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    observe_entry = context.stack.append_observe(
        observe_content,
        actor="researcher",
        thread_id=context.thread_id,
        run_id=context.run_id,
        stage=action.stage,
        priority=action.priority,
        result_ref=artifact.metadata.artifact_id,
        metadata={
            "action_id": action.action_id,
            "target_agent": "researcher",
            "completion_status": "complete",
            "report_id": ledger.paths.report_id,
            "report_gap_ids": list(research_action.get("gap_ids") or []),
            "report_role": "researcher",
        },
    )
    state_update = _artifact_state_update(artifact.state_update)
    state_update.update({"sp_active_delegate_id": None, "sp_current_stage": action.stage or "research"})
    return HandlerResult(
        next_step="continue",
        state_update=state_update,
        memory_entries=[delegate_entry, observe_entry],
        artifact_refs=state_update.get("sp_current_artifact_refs") or {},
        idempotency_key=action.idempotency_key,
        run_events=[
            make_sp_event("sp.delegate.completed", action_id=action.action_id, run_id=context.run_id, target_agent="researcher", completion_status="complete"),
            make_sp_event(
                "sp.report.research_accepted",
                action_id=action.action_id,
                run_id=context.run_id,
                report_id=ledger.paths.report_id,
                artifact_id=artifact.metadata.artifact_id,
                gap_attempts=changed,
            ),
            make_sp_event("sp.artifact.created", action_id=action.action_id, run_id=context.run_id, artifact_id=artifact.metadata.artifact_id, artifact_type="research_observation", virtual_path=artifact.metadata.virtual_path),
        ],
    )


def _validate_gap_attempts(value: Any, ledger: ReportLedger, task: SPSubagentTask) -> list[dict[str, Any]] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise ReportValidationError("artifact_metadata.gap_attempts must be a list")
    gap_ids = _normalize_report_gap_ids(task.metadata.get("report_gap_ids"))
    result: list[dict[str, Any]] = []
    seen_gap_ids: set[str] = set()
    for index, item in enumerate(value):
        if not isinstance(item, Mapping):
            raise ReportValidationError(f"gap_attempts[{index}] must be an object")
        gap_id = str(item.get("gap_id") or "").strip()
        if gap_id not in gap_ids:
            raise ReportValidationError(f"gap_attempts[{index}] references an unassigned gap: {gap_id}")
        if gap_id in seen_gap_ids:
            raise ReportValidationError(f"gap_attempts contains a duplicate entry for {gap_id}")
        seen_gap_ids.add(gap_id)
        execution = str(item.get("execution") or "").strip().lower()
        if execution not in {"searched", "not_attempted", "technical_error"}:
            raise ReportValidationError(f"gap_attempts[{index}].execution is invalid")
        material_ids = item.get("material_ids") or []
        if not isinstance(material_ids, list):
            raise ReportValidationError(f"gap_attempts[{index}].material_ids must be a list")
        for material_id in material_ids:
            if ledger.material(str(material_id)) is None:
                raise ReportValidationError(f"gap_attempts[{index}] references unknown material: {material_id}")
        result.append(
            {
                "gap_id": gap_id,
                "execution": execution,
                "material_ids": [str(material_id) for material_id in material_ids],
                "note": str(item.get("note") or "").strip(),
            }
        )
    return result


_HOST_RESEARCH_TOOLS = frozenset({"web_search", "web_fetch", "report_fetch_material"})


def _infer_missing_gap_attempts(
    declared: list[dict[str, Any]],
    *,
    gap_ids: list[str],
    host_executions: list[dict[str, Any]],
    ledger: ReportLedger,
    action_id: str,
    stop_reason: str | None,
) -> list[dict[str, Any]]:
    """Preserve host-observed research without changing the round definition.

    A missing declaration is not proof that no research happened.  When the host
    saw research tools, record a technical/incomplete attempt rather than
    ``not_attempted``.  A successful fetch does not by itself charge a round here:
    the existing round definition counts only an explicit ``searched`` attempt
    plus host success.  The summary/material records remain available for Outline
    to judge evidence sufficiency.
    """
    by_gap = {str(item.get("gap_id")): item for item in declared}
    missing = [gap_id for gap_id in gap_ids if gap_id not in by_gap]
    if not missing:
        return declared
    research_executions = [item for item in host_executions if str(item.get("tool") or "") in _HOST_RESEARCH_TOOLS]
    inferred: list[dict[str, Any]] = []
    for gap_id in missing:
        if research_executions:
            material_ids: list[str] = []
            if len(gap_ids) == 1:
                material_ids = [str(material.get("material_id")) for material in ledger.materials() if str(material.get("action_id") or "") == action_id and gap_id in {str(value) for value in material.get("gap_ids") or []}]
            note = (
                "Host recorded research tool execution but the result did not declare gap_attempts. "
                "No effective round is charged under the existing definition; saved materials and "
                "host execution records are retained for Outline's evidence judgement."
            )
            if material_ids:
                note += f" Materials saved for this gap: {', '.join(material_ids)}."
            if len(gap_ids) > 1:
                note += " The execution cannot be attributed to this gap without an explicit per-gap declaration."
            inferred.append(
                {
                    "gap_id": gap_id,
                    "execution": "technical_error",
                    "material_ids": list(dict.fromkeys(material_ids)),
                    "note": note,
                }
            )
        elif stop_reason:
            inferred.append(
                {
                    "gap_id": gap_id,
                    "execution": "technical_error",
                    "material_ids": [],
                    "note": f"Research delegation ended with stop_reason={stop_reason} before an attempt declaration.",
                }
            )
        else:
            inferred.append(
                {
                    "gap_id": gap_id,
                    "execution": "not_attempted",
                    "material_ids": [],
                    "note": "No host research tool execution or declared attempt was recorded.",
                }
            )
    return [*declared, *inferred]


def _validate_host_executions(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ReportValidationError("host_tool_execution_records must be a list")
    result: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        result.append({"tool": str(item.get("tool") or "unknown"), "ok": bool(item.get("ok")), "detail": str(item.get("detail") or "")})
    return result


def _artifact_state_update(adapter_update: Mapping[str, Any]) -> dict[str, Any]:
    update = dict(adapter_update)
    refs = update.get("sp_current_artifact_refs")
    if isinstance(refs, Mapping):
        update["sp_current_artifact_refs"] = {**dict(refs), SP_CONCURRENT_MERGE_MODE_KEY: True}
    return update


def _replay_result(action: SPAction, context: HandlerContext, role: str, record: Mapping[str, Any]) -> HandlerResult:
    entry = context.stack.append_observe(
        json.dumps({"report_id": record.get("report_id"), "role": role, "already_accepted": True, "action_id": action.action_id}, ensure_ascii=False),
        actor=role,
        thread_id=context.thread_id,
        run_id=context.run_id,
        stage=action.stage,
        priority=action.priority,
        metadata={"action_id": action.action_id, "target_agent": role, "completion_status": "complete", "report_role": role},
    )
    return HandlerResult(
        next_step="continue",
        state_update={"sp_active_delegate_id": None},
        memory_entries=[entry],
        idempotency_key=action.idempotency_key,
        run_events=[make_sp_event("sp.report.result_replayed", action_id=action.action_id, run_id=context.run_id, report_role=role)],
    )


def _outline_candidate_text(content: Any, *, source_kind: str) -> str | None:
    """Return candidate text only when the source/structure supports it.

    Delivery files and artifact_content are generated planning artifacts, so a
    non-empty value is a candidate even when the JSON is incomplete.  A fallback
    ``result.result`` is candidate text only when it structurally parses as a
    tree; stop notices and prose diagnostics are not trees.
    """
    if isinstance(content, Mapping):
        text = json.dumps(content, ensure_ascii=False, indent=2)
    elif isinstance(content, str):
        text = content
    elif content is None:
        return None
    else:
        text = json.dumps(content, ensure_ascii=False, default=str)
    if not text.strip():
        return None
    if source_kind in {"delivery_file", "artifact_content"}:
        return text
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        stripped = text.lstrip()
        if stripped.startswith("{") and any(marker in text for marker in ('"nodes"', '"requirements"', '"report_title"')):
            return text
        return None
    if isinstance(parsed, Mapping) and any(key in parsed for key in ("nodes", "requirements", "report_title")):
        return text
    return None


def _store_rejected_outline(
    ledger: ReportLedger,
    action: SPAction,
    result: SPSubagentResult,
    error: str,
    *,
    source_text: str | None = None,
    source_kind: str = "result",
) -> dict[str, Any] | None:
    """Persist only a real tree candidate, never a diagnostic as a tree."""
    result_source = str((result.artifact_metadata or {}).get("result_source") or "")
    if source_kind != "delivery_file" and result_source == "recovered_tool_evidence":
        return None
    content = source_text if source_text is not None else result.artifact_content
    if source_text is None and content is None:
        content = result.result
    text = _outline_candidate_text(content, source_kind=source_kind)
    if text is None:
        return None
    parse_error = None
    try:
        json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        parse_error = str(exc)
    directory = ledger.paths.directory / "outline"
    path = directory / f"rejected-{action.action_id}.json"
    report_store.write_text_atomic(path, text)
    record = {
        "path": str(path),
        "virtual_path": ledger.paths.virtual(path),
        "sha256": report_store.sha256_text(text),
        "chars": len(text),
        "action_id": action.action_id,
        "kind": "tree_candidate",
        "errors": str(error)[:4000],
        "created_at": utc_now_iso(),
    }
    if parse_error is not None:
        record["parse_error"] = parse_error[:1000]
    ledger.payload["rejected_outline"] = record
    ledger.save()
    return record


def _rejection(
    action: SPAction,
    context: HandlerContext,
    message: str,
    *,
    reason: str,
    state_update: Mapping[str, Any] | None = None,
    stop_reason: str | None = None,
    finish_reason: str | None = None,
    completion_status: str | None = None,
    draft_exists: bool | None = None,
    technical: bool = False,
) -> HandlerResult:
    update = {"sp_active_delegate_id": None, **dict(state_update or {})}
    details = {
        key: value
        for key, value in {
            "stop_reason": stop_reason,
            "finish_reason": finish_reason,
            "completion_status": completion_status,
            "draft_exists": draft_exists,
            "technical": technical,
        }.items()
        if value is not None
    }
    event = make_sp_event("sp.report.result_rejected", action_id=action.action_id, run_id=context.run_id, reason=reason, error=message)
    event["payload"].update(details)
    return HandlerResult(
        next_step="error_recoverable",
        state_update=update,
        idempotency_key=action.idempotency_key,
        error=message,
        run_events=[event],
    )


def _fail_action_quietly(context: HandlerContext, action_id: str, message: str) -> None:
    try:
        report = report_context(context.state)
        if not report.is_active:
            return
        paths = _paths_for_context(report)
        with report_store.report_lock(paths):
            ledger = ReportLedger.load(paths)
            ledger.fail_research_action(action_id, message)
            ledger.save()
    except Exception:  # noqa: BLE001 - preserving the original rejection is more useful
        return


def record_human_feedback_input(
    state: Mapping[str, Any],
    feedback: str,
    *,
    pending: Mapping[str, Any] | None,
    source_message_id: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any] | None:
    """Persist a HITL answer and return related gaps to awaiting_outline."""
    context = report_context(state)
    if not context.is_active:
        return None
    paths = _paths_for_context(context)
    with report_store.report_lock(paths):
        ledger = ReportLedger.load(paths)
        ledger.register_run(run_id)
        pending = pending or {}
        interaction_id = str(pending.get("interaction_id") or "") or None
        metadata = pending.get("metadata") if isinstance(pending.get("metadata"), Mapping) else {}
        gap_ids = _normalize_report_gap_ids(metadata.get("report_gap_ids"))
        input_id = ledger.add_user_input(
            feedback,
            source="hitl_feedback",
            interaction_id=interaction_id,
            source_message_id=source_message_id,
        )
        if gap_ids:
            ledger.mark_gaps_awaiting_outline(gap_ids, input_id=input_id)
        ledger.save()
        return {"input_id": input_id, "gap_ids": gap_ids}


def prepare_ask_human(action: SPAction, context: HandlerContext, interaction: Any) -> None:
    gap_ids = _normalize_report_gap_ids(action.metadata.get("report_gap_ids")) if action.metadata.get("report_gap_ids") else []
    if not gap_ids:
        return
    context_info = active_report_required(context.state)
    paths = _paths_for_context(context_info)
    with report_store.report_lock(paths):
        ledger = ReportLedger.load(paths)
        ledger.bind_interaction(gap_ids, interaction.interaction_id)
        ledger.save()


def finish_block_reason(context: HandlerContext) -> str | None:
    context_info = report_context(context.state)
    if context_info.status == "error":
        return f"Report state is unavailable: {context_info.error}"
    if context_info.status != "active":
        return None
    try:
        ledger = ReportLedger.load_for_context(context_info)
    except Exception as exc:  # noqa: BLE001 - delivery must not proceed on unreadable state
        return f"Report ledger cannot be read: {exc}"
    reason = ledger.block_finish_reason()
    return f"Active report cannot be delivered in P1/P2/P3: {reason}" if reason else None


def report_finish_target(context: HandlerContext) -> dict[str, Any] | None:
    """Return the ledger's current final refs or a historical report's refs."""
    context_info = report_context(context.state)
    if not context_info.is_enabled:
        return None
    try:
        ledger = ReportLedger.load_for_context(context_info)
    except Exception as exc:  # noqa: BLE001 - finish will surface the state error separately
        return {"status": "error", "error": str(exc), "refs": []}
    status = str(ledger.payload.get("status") or context_info.status)
    if status == "delivered" and ledger.payload.get("dialogue_turn"):
        from deerflow.sp.report.turns.adapter import publish_delivered

        publish_delivered(context, ledger)
    final = ledger.payload.get("final_report") if isinstance(ledger.payload.get("final_report"), Mapping) else None
    if status == "active" and final is not None:
        refs = {str(value) for value in (final.get("artifact_id"), final.get("virtual_path"), final.get("path")) if value}
        return {
            "status": "active",
            "final_artifact_id": final.get("artifact_id"),
            "final_virtual_path": final.get("virtual_path"),
            "final_path": final.get("path"),
            "refs": refs,
        }
    historical_refs: set[str] = set()
    for item in ledger.payload.get("final_reports") or []:
        if isinstance(item, Mapping):
            historical_refs.update(str(value) for value in (item.get("artifact_id"), item.get("virtual_path"), item.get("path")) if value)
    delivered = ledger.payload.get("delivered") if isinstance(ledger.payload.get("delivered"), Mapping) else None
    for item in [ledger.payload.get("final_report"), delivered, *(ledger.payload.get("delivery_history") or [])]:
        if isinstance(item, Mapping):
            historical_refs.update(str(value) for value in (item.get("artifact_id"), item.get("final_artifact_id"), item.get("final_path"), item.get("virtual_path"), item.get("path")) if value)
    target = {"status": status, "refs": historical_refs}
    if status == "delivered" and delivered is not None:
        target.update(
            {
                "delivered": dict(delivered),
                "delivery_id": delivered.get("delivery_id"),
                "action_id": delivered.get("action_id"),
                "run_id": delivered.get("run_id"),
                "final_artifact_id": delivered.get("final_artifact_id") or (final or {}).get("artifact_id"),
                "final_virtual_path": delivered.get("final_path") or (final or {}).get("virtual_path"),
            }
        )
    return target


def deliver_report(context: HandlerContext, action: SPAction) -> dict[str, Any] | None:
    """Perform the one-way delivery transaction only for the active report."""
    context_info = report_context(context.state)
    if context_info.status == "error":
        raise ReportValidationError(f"report state is unavailable: {context_info.error}")
    if not context_info.is_enabled or context_info.status != "active":
        return None
    paths = _paths_for_context(context_info)
    with report_store.report_lock(paths):
        ledger = ReportLedger.load(paths)
        if ledger.payload.get("status") != "active":
            return None
        existing = ledger.payload.get("delivered") if isinstance(ledger.payload.get("delivered"), Mapping) else None
        final = ledger.payload.get("final_report") if isinstance(ledger.payload.get("final_report"), Mapping) else None
        if existing is not None:
            if final is not None and existing.get("final_report_id") == final.get("candidate_id") and existing.get("sha256") == final.get("sha256"):
                return dict(existing)
            raise ReportValidationError("report is already delivered with a different final report")
        reason = ledger.block_finish_reason()
        if reason:
            raise ReportValidationError(reason)
        final_error = report_assembly.final_binding_error(ledger)
        if final_error:
            raise ReportValidationError(final_error)
        if final is None:
            raise ReportValidationError("no current final report")
        delivery_id = report_store.next_identifier(
            "dlv",
            [str(item.get("delivery_id")) for item in ledger.payload.get("delivery_history") or [] if isinstance(item, Mapping)] + [str((ledger.payload.get("delivered") or {}).get("delivery_id"))],
        )
        review = ledger.payload.get("review") if isinstance(ledger.payload.get("review"), Mapping) else {}
        delivered = {
            "delivery_id": delivery_id,
            "status": "delivered",
            "final_report_id": final.get("candidate_id"),
            "final_version": final.get("version"),
            "final_path": final.get("virtual_path"),
            "final_artifact_id": final.get("artifact_id"),
            "review_id": review.get("review_id"),
            "candidate_id": final.get("candidate_id"),
            "inputs_digest": final.get("inputs_digest"),
            "sha256": final.get("sha256"),
            "delivered_at": utc_now_iso(),
            "action_id": action.action_id,
            "run_id": context.run_id,
        }
        delivery_path = ledger.paths.delivery_file(delivery_id)
        report_store.write_json_atomic(delivery_path, delivered)
        ledger.payload["delivered"] = delivered
        ledger.payload["status"] = "delivered"
        from deerflow.sp.report import acceptance as report_acceptance

        acceptance = report_acceptance.acceptance_state(ledger)
        acceptance["status"] = "delivered"
        acceptance["pending_action_id"] = None
        acceptance["retry_kind"] = None
        ledger.save()
    from deerflow.sp.report.turns.adapter import publish_delivered

    publish_delivered(context, ledger)
    return delivered


def control_context(state: Mapping[str, Any] | None) -> dict[str, Any] | None:
    context_info = report_context(state)
    if context_info.status == "disabled":
        return None
    if context_info.status == "error":
        return {"status": "error", "error": context_info.error, "instructions": CONTEXT_INSTRUCTIONS}
    try:
        ledger = ReportLedger.load_for_context(context_info)
    except Exception as exc:  # noqa: BLE001 - expose the technical fault, not a silent disable
        return {"status": "error", "error": str(exc), "instructions": CONTEXT_INSTRUCTIONS}
    return {"report": ledger.control_summary(), "instructions": CONTEXT_INSTRUCTIONS}


def _report_gap_ids_from_payload(payload: Mapping[str, Any]) -> list[str]:
    metadata = payload.get("metadata")
    raw = metadata.get("report_gap_ids") if isinstance(metadata, Mapping) else None
    if raw is None:
        raw = payload.get("report_gap_ids")
    if raw is None:
        return []
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if isinstance(item, str) and item.strip()]


def _gap_attempted_for_current_tree(gap: Mapping[str, Any], ledger: ReportLedger) -> bool:
    """Return True only for a research attempt bound to the current tree.

    The binding is structural: a research action records the accepted tree
    version at dispatch time. History timestamps are not used, so an old-round
    result can share the same second as a newly accepted tree without being
    mistaken for a new-round attempt.
    """

    tree = ledger.payload.get("tree")
    current_version = int(tree.get("version")) if isinstance(tree, Mapping) and tree.get("version") is not None else None
    if current_version is None:
        return False
    for entry in reversed(gap.get("history") or []):
        if not isinstance(entry, Mapping) or str(entry.get("event") or "") not in {"research_result", "research_failed"}:
            continue
        action_id = str(entry.get("action_id") or "").strip()
        if not action_id:
            continue
        action = ledger.action(action_id)
        if action is None:
            continue
        action_gaps = {str(item) for item in action.get("gap_ids") or []}
        if str(gap.get("gap_id")) not in action_gaps:
            continue
        try:
            action_version = int(action.get("tree_version")) if action.get("tree_version") is not None else None
        except (TypeError, ValueError):
            action_version = None
        if action_version == current_version:
            return True
    return False


def _load_report_ledger_for_gate(state: Mapping[str, Any] | None) -> ReportLedger | None:
    context_info = report_context(state)
    if not context_info.is_active:
        return None
    paths = _paths_for_context(context_info)
    # Read under the existing short ledger lock only; never hold it across a
    # model/network wait.
    with report_store.report_lock(paths):
        return ReportLedger.load(paths)


def _outline_revision_has_external_cause(state: Mapping[str, Any] | None, ledger: ReportLedger) -> bool:
    """A user adjustment, protocol repair, or feedback revision is not a
    centralized research judgment and must not wait for unrelated open gaps."""

    if isinstance(state, Mapping) and isinstance(state.get("sp_report_protocol_error"), Mapping):
        return True
    if ledger.unapplied_input_ids():
        return True
    return any(str(item.get("status") or "") in {"open", "handed_off"} for item in report_writing.feedback_entries(ledger))


def report_delegate_dispatch_error(
    state: Mapping[str, Any] | None,
    tool_call_id: str,
    *,
    payload: Mapping[str, Any],
    payload_builder: Callable[[Mapping[str, Any], str], Mapping[str, Any]],
    run_id: str | None = None,
) -> str | None:
    """Return a precise block reason for a report delegation, or None.

    Independent Researchers may run together when they belong to the same
    accepted tree and their gap sets are disjoint. Outline/Writer stay
    sequential, and Outline waits until every open gap selected for this round
    has returned one attempt (success, failure, timeout, or partial).
    """
    context_info = report_context(state)
    if not context_info.is_active:
        return None
    messages = state.get("messages") if isinstance(state, Mapping) else None
    if not isinstance(messages, list):
        return None
    latest = next((message for message in reversed(messages) if isinstance(message, AIMessage)), None)
    if latest is None or not isinstance(latest.tool_calls, list):
        return None
    from deerflow.sp.actions.router import ActionRouter

    calls: list[dict[str, Any]] = []
    current_invalid = False
    for call in latest.tool_calls:
        if not isinstance(call, Mapping) or str(call.get("name") or "") != "sp_delegate":
            continue
        call_id = str(call.get("id") or "")
        candidate = dict(payload) if call_id == tool_call_id else dict(payload_builder(dict(call.get("args") or {}), call_id))
        try:
            target = ActionRouter.effective_delegate_target(candidate, state, run_id=run_id)
        except ActionValidationError:
            # Let the dispatcher preserve its own validation error. An invalid
            # call must not consume a parallel slot or block a valid sibling.
            if call_id == tool_call_id:
                current_invalid = True
            continue
        if target in REPORT_DELEGATE_ROLES:
            calls.append(
                {
                    "call_id": call_id,
                    "role": target,
                    "gaps": _report_gap_ids_from_payload(candidate),
                    "order": len(calls),
                }
            )
    if current_invalid:
        return None
    current = next((item for item in calls if item["call_id"] == tool_call_id), None)
    if current is None:
        return None
    role = str(current["role"])
    if role not in {"outline", "researcher", "reporter"}:
        return None
    current_order = int(current["order"])
    if role == "reporter":
        ledger = _load_report_ledger_for_gate(state)
        if ledger is not None and (ledger.payload.get("writer_pipeline") or {}).get("managed"):
            return "Report writing is owned by the ledger-driven pipeline. Do not dispatch Writer calls from Central; handle Outline feedback or missing write requests instead."

    if role == "researcher":
        if any(item["role"] in {"outline", "reporter"} and item["order"] < current_order for item in calls):
            return "Report roles are not mixed in one batch: dispatch the research batch and the Outline/Writer phase separately."
        gap_ids = list(current["gaps"])
        if not gap_ids:
            prior_researchers = [item for item in calls if item["role"] == "researcher" and item["call_id"] != tool_call_id and item["order"] < current_order]
            if prior_researchers:
                return "Report research delegation is missing report_gap_ids; only one research call can be dispatched without gap identity."
            return None
        ledger = _load_report_ledger_for_gate(state)
        if ledger is None:
            return None
        if any(str(request.get("status") or "") == "in_flight" for request in report_writing.write_requests(ledger)):
            return "Report research delegation blocked: the Writer is still running; wait for the writing phase to finish."
        in_flight_gaps: set[str] = set()
        for action in (ledger.payload.get("actions") or {}).values():
            if isinstance(action, Mapping) and str(action.get("status") or "") == "in_flight":
                in_flight_gaps.update(str(gap_id) for gap_id in action.get("gap_ids") or [])
        seen_in_batch: set[str] = set()
        for item in calls:
            if item["call_id"] == tool_call_id:
                break
            if item["role"] == "researcher":
                seen_in_batch.update(item["gaps"])
        duplicate = seen_in_batch.intersection(gap_ids)
        if duplicate:
            return "Report research delegation blocked: gap(s) " + ", ".join(sorted(duplicate)) + " are already in this batch; gap sets must be disjoint."
        for gap_id in gap_ids:
            gap = ledger.gap(gap_id)
            if gap is None:
                return None
            if gap_id in in_flight_gaps or str(gap.get("status") or "") == "in_flight":
                return f"Report research delegation blocked: gap {gap_id} already has an in-flight research action."
            if str(gap.get("status") or "") != "open":
                return f"Report research delegation blocked: gap {gap_id} is {gap.get('status')}; only open gaps can be dispatched."
            if ledger.has_returned_research(gap_id) and int(gap.get("additional_rounds") or 0) <= 0:
                return f"Report research delegation blocked: gap {gap_id} already returned in the fixed round; a user-authorized continuation is required before another attempt."
        return None

    # Outline and Writer are single report calls in a batch and wait for any
    # in-flight research batch. Outline additionally waits until all open gaps
    # selected for this round have been attempted once.
    if any(item["call_id"] != tool_call_id and item["order"] < current_order for item in calls):
        return "Report Outline/Writer delegations are sequential and cannot share a batch with an earlier report delegation."
    ledger = _load_report_ledger_for_gate(state)
    if ledger is None:
        return None
    active_research: list[str] = []
    for action in (ledger.payload.get("actions") or {}).values():
        if isinstance(action, Mapping) and str(action.get("status") or "") == "in_flight":
            active_research.extend(str(gap_id) for gap_id in action.get("gap_ids") or [])
    if active_research:
        return "Report Outline/Writer delegation blocked: research is still in flight for gap(s) " + ", ".join(sorted(set(active_research))) + "; wait for the whole batch and judge all awaiting_outline results together."
    if any(str(request.get("status") or "") == "in_flight" for request in report_writing.write_requests(ledger)):
        return "Report Outline delegation blocked: a Writer delegation is still running; wait for it to finish before revising the tree."
    tree = ledger.payload.get("tree")
    tree_version = int(tree.get("version")) if isinstance(tree, Mapping) and tree.get("version") is not None else None
    open_unattempted = [str(gap.get("gap_id")) for gap in ledger.gaps() if str(gap.get("status") or "") == "open" and not _gap_attempted_for_current_tree(gap, ledger)]
    if role == "outline" and tree_version is not None and open_unattempted and not _outline_revision_has_external_cause(state, ledger):
        return "Report Outline delegation blocked: gap(s) " + ", ".join(sorted(open_unattempted)) + " have not been attempted in this research round; dispatch the remaining selected research batch before central judgment."
    if role == "reporter":
        awaiting = [str(gap.get("gap_id")) for gap in ledger.gaps() if str(gap.get("status") or "") == "awaiting_outline"]
        if awaiting:
            return "Report Writer delegation blocked: gap(s) " + ", ".join(sorted(awaiting)) + " are awaiting Outline judgment; let Outline judge all returned results before writing."
        awaiting_user = [str(gap.get("gap_id")) for gap in ledger.gaps() if str(gap.get("status") or "") == "awaiting_user"]
        if awaiting_user:
            return "Report Writer delegation blocked: gap(s) " + ", ".join(sorted(awaiting_user)) + " need a user decision before prose can be written; ask the user first."
        if open_unattempted:
            return "Report Writer delegation blocked: gap(s) " + ", ".join(sorted(open_unattempted)) + " still need a research attempt; complete the research round before writing."
    return None


def report_delegate_is_serial(
    state: Mapping[str, Any] | None,
    tool_call_id: str,
    *,
    payload: Mapping[str, Any],
    payload_builder: Callable[[Mapping[str, Any], str], Mapping[str, Any]],
    run_id: str | None = None,
) -> bool:
    """Backward-compatible boolean wrapper for the report dispatch gate."""
    return (
        report_delegate_dispatch_error(
            state,
            tool_call_id,
            payload=payload,
            payload_builder=payload_builder,
            run_id=run_id,
        )
        is None
    )


def gap_dispatch_summary(ledger: ReportLedger) -> dict[str, Any]:
    return {
        "report_id": ledger.payload.get("report_id"),
        "gaps": [{"gap_id": gap.get("gap_id"), "status": gap.get("status"), "next_action": gap_next_action(gap)} for gap in ledger.gaps() if gap.get("status") in ACTIVE_GAP_STATUSES],
    }
