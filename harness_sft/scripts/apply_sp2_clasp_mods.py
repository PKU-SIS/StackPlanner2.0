"""Idempotently apply CLaSP configurable modifications (Mod-1, Mod-2, Mod-3) to StackPlanner 2.0.

All new behaviors default to False/None so stock StackPlanner 2.0 behavior is 100% preserved
unless explicitly enabled via Settings / CLI / runnable_config.
"""

from __future__ import annotations

import sys
from pathlib import Path


def replace_once(path: Path, old: str, new: str, *, marker: str) -> None:
    text = path.read_text(encoding="utf-8")
    if marker in text:
        print(f"[skip] {path.name}: already contains {marker}")
        return
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"{path}: expected exactly 1 occurrence of target block, found {count}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"[applied] {path.name}: {marker}")


def patch_central_prompt(repo: Path) -> None:
    path = repo / "backend/packages/harness/deerflow/sp/central/prompt.py"
    marker = "def build_central_action_prompt("
    text = path.read_text(encoding="utf-8")
    if marker in text:
        print(f"[skip] {path.name}: already contains {marker}")
        return
    addition = '''

_NEW_CONVERSATION_PREFLIGHT_RULE = """- When `<sp-task-context>` reports `conversation_status: new_conversation`, the
  first CentralAgent decision must be exactly one `sp_recall_memory` preflight.
  Do this before delegation, web research, clarification, direct answering, or
  finishing, even when the user request looks simple. Query broadly for
  reusable user preferences, personal context, project facts, and prior
  corrections; do not guess a narrow topic before recall. Once a
  `recall_memory` entry exists in the current task memory, continue normally
  and never repeat this new-conversation preflight in the same run.\\n"""


def build_central_action_prompt(*, skip_empty_memory_preflight: bool = False) -> str:
    """Return CENTRAL_AGENT_ACTION_PROMPT, optionally omitting empty-memory benchmark preflight."""
    if not skip_empty_memory_preflight:
        return CENTRAL_AGENT_ACTION_PROMPT
    if _NEW_CONVERSATION_PREFLIGHT_RULE not in CENTRAL_AGENT_ACTION_PROMPT:
        raise RuntimeError("CENTRAL_AGENT_ACTION_PROMPT preflight block drifted; update _NEW_CONVERSATION_PREFLIGHT_RULE")
    prompt = CENTRAL_AGENT_ACTION_PROMPT.replace(_NEW_CONVERSATION_PREFLIGHT_RULE, "", 1)
    prompt = prompt.replace(" The one-time new-conversation preflight above is the\\n  exception.", "")
    return prompt
'''
    assert (
        "- When `<sp-task-context>` reports `conversation_status: new_conversation`, the\n"
        "  first CentralAgent decision must be exactly one `sp_recall_memory` preflight."
    ) in text, "Preflight text mismatch in prompt.py"
    path.write_text(text + addition, encoding="utf-8")
    print(f"[applied] {path.name}: {marker}")

    init_path = repo / "backend/packages/harness/deerflow/sp/central/__init__.py"
    replace_once(
        init_path,
        "from deerflow.sp.central.prompt import CENTRAL_AGENT_ACTION_PROMPT",
        "from deerflow.sp.central.prompt import CENTRAL_AGENT_ACTION_PROMPT, build_central_action_prompt",
        marker="build_central_action_prompt",
    )


def patch_agent_tools(repo: Path) -> None:
    path = repo / "backend/packages/harness/deerflow/sp/agent_tools.py"

    # 1. Add __init__ and _post_read_verification_count to SPFinishAvailabilityMiddleware
    old_cls = """class SPFinishAvailabilityMiddleware(AgentMiddleware[AgentState]):
    \"\"\"Expose FINISH only after a user-deliverable artifact actually exists.

    Ordinary conversational answers end naturally when Central emits text, so
    advertising ``sp_finish`` before an artifact exists only invites invalid
    artifact references and retry loops.  ToolNode still owns the tool for
    replaying existing calls; this middleware only removes its schema from the
    next model binding.
    \"\"\"

    state_schema = AgentState"""

    new_cls = """class SPFinishAvailabilityMiddleware(AgentMiddleware[AgentState]):
    \"\"\"Expose FINISH only after a user-deliverable artifact actually exists.

    Ordinary conversational answers end naturally when Central emits text, so
    advertising ``sp_finish`` before an artifact exists only invites invalid
    artifact references and retry loops.  ToolNode still owns the tool for
    replaying existing calls; this middleware only removes its schema from the
    next model binding.
    \"\"\"

    state_schema = AgentState

    def __init__(
        self,
        *,
        enable_post_read_verification: bool = False,
        max_post_read_verifications: int = 2,
        monotonic_post_read_fallback: bool = False,
    ) -> None:
        super().__init__()
        self._enable_post_read_verification = bool(enable_post_read_verification)
        self._max_post_read_verifications = max(0, int(max_post_read_verifications))
        self._monotonic_post_read_fallback = bool(monotonic_post_read_fallback)

    def _completed_deliverable_for_finish(self, state: Mapping[str, Any]) -> Mapping[str, Any] | None:
        direct = self._completed_deliverable_from_previous_delegate(state)
        if direct is not None or not (self._enable_post_read_verification and self._monotonic_post_read_fallback):
            return direct
        if self._post_read_verification_count(state) < 1:
            return None
        current_run_id = str(state.get("sp_loop_run_id") or "")
        for ref in reversed(list(self._artifact_candidates(state))):
            artifact_type = str(ref.get("type") or "")
            if artifact_type in _INTERMEDIATE_ARTIFACT_TYPES or artifact_type in _REPORT_ARTIFACT_TYPES or not _artifact_is_complete(ref):
                continue
            metadata = ref.get("metadata")
            if not isinstance(metadata, Mapping):
                continue
            if current_run_id and str(ref.get("run_id") or "") != current_run_id:
                continue
            if not self._requires_artifact_delivery(state) and not self._requires_independent_code_verification(ref):
                continue
            if ref.get("artifact_id") or ref.get("virtual_path") or ref.get("artifact_url"):
                return ref
        return None

    @staticmethod
    def _post_read_verification_count(state: Mapping[str, Any]) -> int:
        \"\"\"Count delegations issued after the first complete specialist observation in this run.\"\"\"
        stack = TaskMemoryStack.from_dict(state.get("sp_task_memory"))
        current_run_id = str(state.get("sp_loop_run_id") or "").strip()
        first_complete_idx: int | None = None
        for idx, entry in enumerate(stack.entries):
            if current_run_id and str(entry.run_id or "") != current_run_id:
                continue
            if (
                entry.action == "observe"
                and entry.actor in _SP_SPECIALIST_ROLES
                and entry.metadata.get("completion_status") == "complete"
            ):
                first_complete_idx = idx
                break
        if first_complete_idx is None:
            return 0
        count = 0
        for entry in stack.entries[first_complete_idx + 1 :]:
            if current_run_id and str(entry.run_id or "") != current_run_id:
                continue
            if entry.action == "delegate":
                count += 1
        return count"""

    replace_once(path, old_cls, new_cls, marker="_enable_post_read_verification")

    replace_once(
        path,
        "        completed_deliverable = self._completed_deliverable_from_previous_delegate(state)",
        "        completed_deliverable = self._completed_deliverable_for_finish(state)",
        marker="self._completed_deliverable_for_finish(state)",
    )

    # 2. Unlock post-read verification for artifact mode (completed_deliverable, e.g., CLAUSE)
    old_artifact_block = """            active_tools = [candidate for candidate in request.tools if getattr(candidate, "name", None) == "sp_finish"]
            messages = list(request.messages)
            if not any(getattr(message, "name", None) == _SP_ARTIFACT_FINALIZATION_MESSAGE_NAME for message in messages):
                artifact_id = str(completed_deliverable.get("artifact_id") or completed_deliverable.get("virtual_path") or completed_deliverable.get("artifact_url") or "")
                artifact_type = str(completed_deliverable.get("type") or "generated_file")
                metadata = completed_deliverable.get("metadata")
                preview = metadata.get("finalization_preview") if isinstance(metadata, Mapping) and not metadata.get("finalization_preview_truncated") else None
                preview_instruction = (
                    f"\\nThe following artifact preview is authoritative. Make the summary agree exactly with it and ignore stale prior conclusions:\\n<artifact-finalization-preview>\\n{preview}\\n</artifact-finalization-preview>\\n"
                    if isinstance(preview, str) and preview.strip()
                    else ""
                )
                messages.append(
                    HumanMessage(
                        name=_SP_ARTIFACT_FINALIZATION_MESSAGE_NAME,
                        content=(
                            "<sp-artifact-finalization-required>\\n"
                            "The specialist produced a complete current-run "
                            "downloadable artifact. Call sp_finish exactly "
                            "once now with "
                            f'final_artifact_ref="{artifact_id}" and '
                            f'required_artifact_type="{artifact_type}". Pass '
                            "a concise user-facing completion text in "
                            "`summary`, match the latest visible user's "
                            "language, do not ask another question, and do "
                            f"not delegate more work.{preview_instruction}\\n"
                            "</sp-artifact-finalization-required>"
                        ),
                        additional_kwargs={"hide_from_ui": True},
                    )
                )
            return request.override(tools=active_tools, messages=messages)"""

    new_artifact_block = """            can_verify_artifact = (
                self._enable_post_read_verification
                and self._post_read_verification_count(state) < self._max_post_read_verifications
            )
            artifact_id = str(completed_deliverable.get("artifact_id") or completed_deliverable.get("virtual_path") or completed_deliverable.get("artifact_url") or "")
            artifact_type = str(completed_deliverable.get("type") or "generated_file")
            metadata = completed_deliverable.get("metadata")
            preview = metadata.get("finalization_preview") if isinstance(metadata, Mapping) and not metadata.get("finalization_preview_truncated") else None
            preview_instruction = (
                f"\\nThe following artifact preview is authoritative. Make the summary agree exactly with it and ignore stale prior conclusions:\\n<artifact-finalization-preview>\\n{preview}\\n</artifact-finalization-preview>\\n"
                if isinstance(preview, str) and preview.strip()
                else ""
            )
            if can_verify_artifact:
                active_tools = [
                    candidate
                    for candidate in request.tools
                    if getattr(candidate, "name", None) in {"sp_finish", "sp_delegate", "sp_think"}
                ]
                note = HumanMessage(
                    name="sp_artifact_verification_or_finish",
                    content=(
                        "<sp-artifact-verification-or-finish>\\n"
                        f'A current-run deliverable artifact is ready (final_artifact_ref="{artifact_id}", '
                        f'required_artifact_type="{artifact_type}"). '
                        "Before finalizing, evaluate whether candidate findings contain potential false positives, "
                        "unsupported interpretations, arithmetic/rule errors, or missed distant sections:\\n"
                        f'- If the artifact is already verified and strictly faithful, call sp_finish now with final_artifact_ref="{artifact_id}", required_artifact_type="{artifact_type}", and a concise `summary`.\\n'
                        f'- If verification or pruning is warranted, call sp_delegate (e.g. target_agent="coder" with stage="verification", input_refs=["{artifact_id}"], and metadata={{"task_kind": "data_processing"}} for script/quote verification, or sp_think before re-delegating to the auditor) to verify and write a cleaned deliverable.{preview_instruction}\\n'
                        "</sp-artifact-verification-or-finish>"
                    ),
                    additional_kwargs={"hide_from_ui": True},
                )
                messages = [m for m in request.messages if getattr(m, "name", None) not in {note.name, _SP_ARTIFACT_FINALIZATION_MESSAGE_NAME}]
                return request.override(tools=active_tools, messages=[*messages, note])
            active_tools = [candidate for candidate in request.tools if getattr(candidate, "name", None) == "sp_finish"]
            messages = [m for m in request.messages if getattr(m, "name", None) != "sp_artifact_verification_or_finish"]
            if not any(getattr(message, "name", None) == _SP_ARTIFACT_FINALIZATION_MESSAGE_NAME for message in messages):
                messages.append(
                    HumanMessage(
                        name=_SP_ARTIFACT_FINALIZATION_MESSAGE_NAME,
                        content=(
                            "<sp-artifact-finalization-required>\\n"
                            "The specialist produced a complete current-run "
                            "downloadable artifact. Call sp_finish exactly "
                            "once now with "
                            f'final_artifact_ref="{artifact_id}" and '
                            f'required_artifact_type="{artifact_type}". Pass '
                            "a concise user-facing completion text in "
                            "`summary`, match the latest visible user's "
                            "language, do not ask another question, and do "
                            f"not delegate more work.{preview_instruction}\\n"
                            "</sp-artifact-finalization-required>"
                        ),
                        additional_kwargs={"hide_from_ui": True},
                    )
                )
            return request.override(tools=active_tools, messages=messages)"""

    replace_once(path, old_artifact_block, new_artifact_block, marker="sp_artifact_verification_or_finish")

    # 3. Unlock post-read verification for inline mode (audit_complete, e.g., NBA / FinAuditing)
    old_inline_block = """        active_tools = [candidate for candidate in request.tools if getattr(candidate, "name", None) != "sp_finish"]
        if audit_complete:
            active_tools = [candidate for candidate in active_tools if getattr(candidate, "name", None) not in SP_CONTROL_TOOL_NAMES]
        note = HumanMessage(
            name="sp_text_delivery_protocol",
            content=(
                "<sp-text-delivery-protocol>\\n"
                + ("sp_finish is not bound for this public inline-answer delivery. " if contract.get("delivery_mode") == "inline" else "sp_finish is not bound because no finalizable user-deliverable artifact exists. ")
                + "For a completed conversational audit, deliver the answer as ordinary final assistant content in the exact requested public output shape. "
                "Do not emit FINISH/sp_finish calls, control JSON, pseudo tools, or an outer action envelope. "
                + (
                    "The designated auditor has completed its current-run native audit and all required sources were read. Return the final answer now using that completed audit; no further control action is needed. "
                    if audit_complete
                    else (
                        "If required work or source coverage remains incomplete, use the currently bound controls to complete it and do not claim success. "
                        "Required file/artifact delivery still needs a real complete artifact before FINISH becomes available. "
                    )
                )
                + "\\n</sp-text-delivery-protocol>"
            ),
            additional_kwargs={"hide_from_ui": True},
        )"""

    new_inline_block = """        active_tools = [candidate for candidate in request.tools if getattr(candidate, "name", None) != "sp_finish"]
        can_verify_inline = (
            audit_complete
            and self._enable_post_read_verification
            and self._post_read_verification_count(state) < self._max_post_read_verifications
        )
        if audit_complete and not can_verify_inline:
            active_tools = [candidate for candidate in active_tools if getattr(candidate, "name", None) not in SP_CONTROL_TOOL_NAMES]
        elif can_verify_inline:
            active_tools = [
                candidate
                for candidate in active_tools
                if getattr(candidate, "name", None) in {"sp_delegate", "sp_think"}
            ]
        note = HumanMessage(
            name="sp_text_delivery_protocol",
            content=(
                "<sp-text-delivery-protocol>\\n"
                + ("sp_finish is not bound for this public inline-answer delivery. " if contract.get("delivery_mode") == "inline" else "sp_finish is not bound because no finalizable user-deliverable artifact exists. ")
                + "For a completed conversational audit, deliver the answer as ordinary final assistant content in the exact requested public output shape. "
                "Do not emit FINISH/sp_finish calls, control JSON, pseudo tools, or an outer action envelope. "
                + (
                    'The designated auditor has completed its initial source read. Before emitting the final answer, check whether the task involves multi-step arithmetic, cap/threshold comparisons, cross-file taxonomy checks, or ambiguous operation/entity localization that have not yet been independently verified: if so, call sp_delegate (for example target_agent="coder", stage="verification", metadata={"task_kind": "data_processing"} to run an exact Python check over /mnt/user-data/uploads/). If the conclusion is already verified and solid, emit the final answer directly now as ordinary assistant text without calling any tool. '
                    if can_verify_inline
                    else (
                        "The designated auditor has completed its current-run native audit and all required sources were read. Return the final answer now using that completed audit; no further control action is needed. "
                        if audit_complete
                        else (
                            "If required work or source coverage remains incomplete, use the currently bound controls to complete it and do not claim success. "
                            "Required file/artifact delivery still needs a real complete artifact before FINISH becomes available. "
                        )
                    )
                )
                + "\\n</sp-text-delivery-protocol>"
            ),
            additional_kwargs={"hide_from_ui": True},
        )"""

    replace_once(path, old_inline_block, new_inline_block, marker="can_verify_inline")

    # 4. Mod-1b: Monotonic verification safety in after_model / aafter_model
    old_after_hooks = """    @hook_config(can_jump_to=["model"])
    def after_model(self, state: AgentState, runtime: Any) -> dict[str, Any] | None:
        return self._after_model_update(state, runtime)

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state: AgentState, runtime: Any) -> dict[str, Any] | None:
        return self._after_model_update(state, runtime)"""

    new_after_hooks = """    def _monotonic_after_model_guard(self, state: AgentState, runtime: Any) -> dict[str, Any] | None:
        if (
            self._enable_post_read_verification
            and self._monotonic_post_read_fallback
            and isinstance(state, Mapping)
            and self._post_read_verification_count(state) >= 1
        ):
            contract_update = self._output_contract_update(state)
            if contract_update is not None:
                return contract_update
            if not self._requires_artifact_delivery(state):
                if not source_access_gaps(state) and not public_audit_completion_gaps(state):
                    return None
            elif self._completed_deliverable_for_finish(state) is not None:
                return None
        return self._after_model_update(state, runtime)

    @hook_config(can_jump_to=["model"])
    def after_model(self, state: AgentState, runtime: Any) -> dict[str, Any] | None:
        return self._monotonic_after_model_guard(state, runtime)

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state: AgentState, runtime: Any) -> dict[str, Any] | None:
        return self._monotonic_after_model_guard(state, runtime)"""

    replace_once(path, old_after_hooks, new_after_hooks, marker="def _monotonic_after_model_guard")


def patch_dr2_adapter(repo: Path) -> None:
    path = repo / "backend/packages/harness/deerflow/sp/subagents/dr2_adapter.py"
    old_block = """def render_sp_subagent_prompt(task: SPSubagentTask) -> str:
    \"\"\"Render a structured SP task for a DR2 subagent prompt.\"\"\"
    task.validate_protocol()
    payload = {
        "protocol": task.protocol_payload(),
        "action_id": task.action_id,
        "subagent_type": task.subagent_type,
        "description": task.description,
        "task": task.task,
        "input_refs": task.input_refs,
        "expected_output": task.expected_output,
        "context_refs": task.context_refs,
        "metadata": task.metadata,
    }"""

    new_block = """def render_sp_subagent_prompt(task: SPSubagentTask) -> str:
    \"\"\"Render a structured SP task for a DR2 subagent prompt.\"\"\"
    task.validate_protocol()
    wire_context_refs = dict(task.context_refs) if isinstance(task.context_refs, Mapping) else task.context_refs
    wire_metadata = dict(task.metadata) if isinstance(task.metadata, Mapping) else task.metadata
    dedup_enabled = bool(isinstance(wire_metadata, dict) and wire_metadata.pop("_sp_dedup_duplicate_query", False))
    if (
        dedup_enabled
        and isinstance(wire_context_refs, dict)
        and isinstance(wire_context_refs.get("original_query"), str)
        and wire_context_refs.get("original_query") == wire_context_refs.get("latest_user_input")
        and len(wire_context_refs["original_query"]) > 500
    ):
        wire_context_refs["original_query"] = "<identical to context_refs.latest_user_input; omitted for context efficiency>"
    payload = {
        "protocol": task.protocol_payload(),
        "action_id": task.action_id,
        "subagent_type": task.subagent_type,
        "description": task.description,
        "task": task.task,
        "input_refs": task.input_refs,
        "expected_output": task.expected_output,
        "context_refs": wire_context_refs,
        "metadata": wire_metadata,
    }"""

    replace_once(path, old_block, new_block, marker="_sp_dedup_duplicate_query")


def patch_runtime(repo: Path) -> None:
    path = repo / "backend/packages/harness/deerflow/sp/runtime.py"

    replace_once(
        path,
        "from deerflow.sp.central import CENTRAL_AGENT_ACTION_PROMPT",
        "from deerflow.sp.central import CENTRAL_AGENT_ACTION_PROMPT, build_central_action_prompt",
        marker="build_central_action_prompt",
    )

    # Propagate dedup_duplicate_query to subagent task inside DR2SPExecutorProvider
    old_exec_line = """            _infer_task_skill_selection(
                task,
                available_skill_names=self.available_skill_names,
            )"""
    new_exec_line = """            if bool(context.get("sp_dedup_duplicate_query", configurable.get("sp_dedup_duplicate_query", False))):
                task.metadata["_sp_dedup_duplicate_query"] = True
            _infer_task_skill_selection(
                task,
                available_skill_names=self.available_skill_names,
            )"""
    replace_once(path, old_exec_line, new_exec_line, marker='task.metadata["_sp_dedup_duplicate_query"]')

    old_make_block = """    recovery_limits = runtime_recovery_limits(runtime)
    metadata = dict(config.get("metadata") or {})
    metadata.update(
        {
            "agent_name": STACKPLANNER_ASSISTANT_ID,
            "model_name": model_name,
            "thinking_enabled": thinking_enabled,
            "orchestration_mode": STACKPLANNER_ASSISTANT_ID,
            "central_tool_mode": "sp_actions_only",
            "sp_agent_name": central_context.agent_name or "default",
            "available_skills": sorted(central_context.available_skill_names) if central_context.available_skill_names is not None else None,
            "non_interactive": non_interactive,
            "sp_max_actions": max_central_actions,
            "sp_recovery_limits": recovery_limits,
        }
    )"""

    new_make_block = """    recovery_limits = runtime_recovery_limits(runtime)
    enable_post_read_verification = bool(runtime.get("sp_enable_post_read_verification", False))
    monotonic_post_read_fallback = bool(runtime.get("sp_monotonic_post_read_fallback", False))
    try:
        max_post_read_verifications = max(0, int(runtime.get("sp_max_post_read_verifications", 2)))
    except (TypeError, ValueError):
        max_post_read_verifications = 2
    skip_empty_memory_preflight = bool(runtime.get("sp_skip_empty_memory_preflight", False))
    dedup_duplicate_query = bool(runtime.get("sp_dedup_duplicate_query", False))
    metadata = dict(config.get("metadata") or {})
    metadata.update(
        {
            "agent_name": STACKPLANNER_ASSISTANT_ID,
            "model_name": model_name,
            "thinking_enabled": thinking_enabled,
            "orchestration_mode": STACKPLANNER_ASSISTANT_ID,
            "central_tool_mode": "sp_actions_only",
            "sp_agent_name": central_context.agent_name or "default",
            "available_skills": sorted(central_context.available_skill_names) if central_context.available_skill_names is not None else None,
            "non_interactive": non_interactive,
            "sp_max_actions": max_central_actions,
            "sp_recovery_limits": recovery_limits,
            "sp_enable_post_read_verification": enable_post_read_verification,
            "sp_monotonic_post_read_fallback": monotonic_post_read_fallback,
            "sp_max_post_read_verifications": max_post_read_verifications,
            "sp_skip_empty_memory_preflight": skip_empty_memory_preflight,
            "sp_dedup_duplicate_query": dedup_duplicate_query,
        }
    )"""
    replace_once(path, old_make_block, new_make_block, marker="sp_enable_post_read_verification")

    old_cfg_block = """            "subagent_enabled": False,
            "is_plan_mode": False,
            "non_interactive": non_interactive,
        }"""
    new_cfg_block = """            "subagent_enabled": False,
            "is_plan_mode": False,
            "non_interactive": non_interactive,
            "sp_dedup_duplicate_query": dedup_duplicate_query,
        }"""
    replace_once(path, old_cfg_block, new_cfg_block, marker='"non_interactive": non_interactive,\n            "sp_dedup_duplicate_query": dedup_duplicate_query')

    old_prompt_block = """    prompt_sections = [CENTRAL_AGENT_ACTION_PROMPT]"""
    new_prompt_block = """    prompt_sections = [
        build_central_action_prompt(skip_empty_memory_preflight=skip_empty_memory_preflight)
    ]
    if enable_post_read_verification:
        prompt_sections.append(
            "<sp-closed-loop-verification>\\n"
            "Keep pre-read delegation concise and grounded in the visible prompt without guessing unseen document details. "
            "After the initial auditor returns, actively audit its summary/artifact before delivering: "
            'use sp_delegate to `coder` (with metadata={"task_kind": "data_processing"}) to verify calculations, numerical thresholds, or structured rule checks via Python, '
            "or verify questionable findings to eliminate false positives before final delivery.\\n"
            "</sp-closed-loop-verification>"
        )"""
    replace_once(path, old_prompt_block, new_prompt_block, marker="sp-closed-loop-verification")

    old_graph_tools = """        extra_tools=[tool for tool in build_sp_control_tools() if not non_interactive or tool.name != "sp_ask_human"],
        outer_middlewares=[SPFinishAvailabilityMiddleware()],"""
    new_graph_tools = """        extra_tools=[
            tool
            for tool in build_sp_control_tools()
            if (not non_interactive or tool.name != "sp_ask_human")
            and (not skip_empty_memory_preflight or tool.name != "sp_recall_memory")
        ],
        outer_middlewares=[
            SPFinishAvailabilityMiddleware(
                enable_post_read_verification=enable_post_read_verification,
                max_post_read_verifications=max_post_read_verifications,
                monotonic_post_read_fallback=monotonic_post_read_fallback,
            )
        ],"""
    replace_once(path, old_graph_tools, new_graph_tools, marker="max_post_read_verifications=max_post_read_verifications")


def patch_benchmark_runner_and_cli(repo: Path) -> None:
    runner_path = repo / "dcc_harness/evaluation/benchmark_runner.py"
    old_req = """    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)"""
    new_req = """    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        base_url = str(getattr(self, "openai_api_base", "") or "")
        if "api.deepseek.com" in base_url:
            import datetime as _dt
            from zoneinfo import ZoneInfo as _ZoneInfo
            while True:
                _now = _dt.datetime.now(_ZoneInfo("Asia/Shanghai"))
                if _now.weekday() >= 5:
                    break
                _mins = _now.hour * 60 + _now.minute + _now.second / 60.0
                if (9 * 60 - 5) <= _mins < (12 * 60 + 5):
                    time.sleep(min(30.0, max(1.0, ((12 * 60 + 5) - _mins) * 60.0)))
                    continue
                if (14 * 60 - 5) <= _mins < (18 * 60 + 5):
                    time.sleep(min(30.0, max(1.0, ((18 * 60 + 5) - _mins) * 60.0)))
                    continue
                break
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if "api.deepseek.com" not in base_url and isinstance(payload, dict):
            # Prevent vLLM 32K context HTTP 400 ('max_tokens' > 32768 - prompt_tokens) on long files:
            # when prompt payload is large (>55k chars), let vLLM auto-assign remaining context headroom.
            if len(str(payload.get("messages", ""))) > 55000:
                payload.pop("max_tokens", None)
                payload.pop("max_completion_tokens", None)"""
    replace_once(runner_path, old_req, new_req, marker='if "api.deepseek.com" in base_url:')

    old_settings = """    max_concurrent_subagents: int = 1
    central_timeout: float | None = None
    central_retry_timeout: float | None = None"""

    new_settings = """    max_concurrent_subagents: int = 1
    central_timeout: float | None = None
    central_retry_timeout: float | None = None
    enable_post_read_verification: bool = False
    monotonic_post_read_fallback: bool = False
    max_post_read_verifications: int = 2
    skip_empty_memory_preflight: bool = False
    dedup_duplicate_query: bool = False
    researcher_model: str | None = None
    researcher_base_url: str | None = None
    researcher_api_key_env: str | None = None
    coder_model: str | None = None
    coder_base_url: str | None = None
    coder_api_key_env: str | None = None
    reporter_model: str | None = None
    reporter_base_url: str | None = None
    reporter_api_key_env: str | None = None"""
    replace_once(runner_path, old_settings, new_settings, marker="enable_post_read_verification")

    old_eff = """    if settings.thinking:
        values["extra_body"] = {"thinking": {"type": settings.thinking}}
    # Revalidate so AppConfig rebuilds its native name -> model indexes; merely
    # replacing models[0] leaves get_model_config() pointing at the template.
    payload = app.model_dump(mode="python")
    payload["models"][0].update(values)
    app = AppConfig.model_validate(payload)"""

    new_eff = """    def _build_extra_body(target_url: str) -> dict[str, Any] | None:
        if not settings.thinking:
            return None
        eb: dict[str, Any] = {"thinking": {"type": settings.thinking}}
        if "api.deepseek.com" not in str(target_url or ""):
            eb["chat_template_kwargs"] = {"enable_thinking": settings.thinking == "enabled"}
        return eb

    if settings.thinking:
        values["extra_body"] = _build_extra_body(settings.base_url)
    # Revalidate so AppConfig rebuilds its native name -> model indexes; merely
    # replacing models[0] leaves get_model_config() pointing at the template.
    payload = app.model_dump(mode="python")
    template_model = dict(payload["models"][0])
    payload["models"][0].update(values)
    role_specs = (
        ("sp-researcher", "researcher", settings.researcher_model, settings.researcher_base_url, settings.researcher_api_key_env),
        ("sp-coder", "coder", settings.coder_model, settings.coder_base_url, settings.coder_api_key_env),
        ("sp-reporter", "reporter", settings.reporter_model, settings.reporter_base_url, settings.reporter_api_key_env),
    )
    for sp_role, prefix, r_model, r_url, r_key_env in role_specs:
        if not r_model:
            continue
        role_entry_name = f"{prefix}-benchmark-model"
        role_values = dict(template_model)
        role_values.update(values)
        role_values["name"] = role_entry_name
        role_values["display_name"] = f"{prefix.title()} Benchmark API"
        role_values["model"] = r_model
        effective_r_url = r_url or settings.base_url
        if r_url:
            role_values["base_url"] = r_url
        if settings.thinking:
            role_values["extra_body"] = _build_extra_body(effective_r_url)
        if r_key_env:
            role_values["api_key"] = os.environ.get(r_key_env) or "EMPTY"
        payload["models"].append(role_values)
        payload.setdefault("subagents", {}).setdefault("agents", {}).setdefault(sp_role, {})["model"] = role_entry_name
    app = AppConfig.model_validate(payload)"""
    replace_once(runner_path, old_eff, new_eff, marker="role_entry_name")

    old_cfg = """    config = {
        "configurable": {
            **context,
            "model_name": app.models[0].name,
            "max_concurrent_subagents": settings.max_concurrent_subagents,
            "sp_max_actions": settings.max_iterations,
        },
        "context": context,
    }"""
    new_cfg = """    config = {
        "configurable": {
            **context,
            "model_name": app.models[0].name,
            "max_concurrent_subagents": settings.max_concurrent_subagents,
            "sp_max_actions": settings.max_iterations,
            "sp_enable_post_read_verification": settings.enable_post_read_verification,
            "sp_monotonic_post_read_fallback": settings.monotonic_post_read_fallback,
            "sp_max_post_read_verifications": settings.max_post_read_verifications,
            "sp_skip_empty_memory_preflight": settings.skip_empty_memory_preflight,
            "sp_dedup_duplicate_query": settings.dedup_duplicate_query,
        },
        "context": context,
    }"""
    replace_once(runner_path, old_cfg, new_cfg, marker='"sp_enable_post_read_verification": settings.enable_post_read_verification')

    cli_path = repo / "scripts/infer_sp_benchmarks.py"
    old_cli_args = """    p.add_argument(
        "--check-config",
        action="store_true",
        help="Offline tool/credential-presence check; no model request",
    )"""
    new_cli_args = """    p.add_argument(
        "--enable-post-read-verification",
        action="store_true",
        help="CLaSP Mod-1: keep sp_delegate/sp_think bound for bounded post-read verification",
    )
    p.add_argument(
        "--monotonic-post-read-fallback",
        action="store_true",
        help="CLaSP Mod-1b: preserve completed source audit or deliverable when auxiliary post-read verification returns partial",
    )
    p.add_argument(
        "--max-post-read-verifications",
        type=int,
        default=2,
        help="Maximum delegations permitted after the first complete source audit (default: 2)",
    )
    p.add_argument(
        "--skip-empty-memory-preflight",
        action="store_true",
        help="CLaSP Mod-2: omit mandatory turn-1 sp_recall_memory preflight on isolated benchmark runs",
    )
    p.add_argument(
        "--dedup-duplicate-query",
        action="store_true",
        help="CLaSP Mod-3: deduplicate identical original_query and latest_user_input in subagent wire prompt",
    )
    for _role in ("researcher", "coder", "reporter"):
        p.add_argument(f"--{_role}-model", default=None, help=f"Optional model override for sp-{_role}")
        p.add_argument(f"--{_role}-base-url", type=endpoint, default=None, help=f"Optional base URL override for sp-{_role}")
        p.add_argument(f"--{_role}-api-key-env", default=None, help=f"Optional API key env var override for sp-{_role}")
    p.add_argument(
        "--check-config",
        action="store_true",
        help="Offline tool/credential-presence check; no model request",
    )"""
    replace_once(cli_path, old_cli_args, new_cli_args, marker="--enable-post-read-verification")

    old_cli_settings = """        recover_qwen_tool_calls=args.recover_qwen_tool_calls,
        dataset_plugins=specs,
    )"""
    new_cli_settings = """        recover_qwen_tool_calls=args.recover_qwen_tool_calls,
        dataset_plugins=specs,
        enable_post_read_verification=args.enable_post_read_verification,
        monotonic_post_read_fallback=args.monotonic_post_read_fallback,
        max_post_read_verifications=args.max_post_read_verifications,
        skip_empty_memory_preflight=args.skip_empty_memory_preflight,
        dedup_duplicate_query=args.dedup_duplicate_query,
        researcher_model=args.researcher_model,
        researcher_base_url=args.researcher_base_url,
        researcher_api_key_env=args.researcher_api_key_env,
        coder_model=args.coder_model,
        coder_base_url=args.coder_base_url,
        coder_api_key_env=args.coder_api_key_env,
        reporter_model=args.reporter_model,
        reporter_base_url=args.reporter_base_url,
        reporter_api_key_env=args.reporter_api_key_env,
    )"""
    replace_once(cli_path, old_cli_settings, new_cli_settings, marker="enable_post_read_verification=args.enable_post_read_verification")


def patch_subagent_executor(repo: Path) -> None:
    path = repo / "backend/packages/harness/deerflow/subagents/executor.py"
    old_block = """            logger.info(f"[trace={self.trace_id}] Subagent {self.config.name} completed async execution")
            token_usage_records = collector.snapshot_records()
            final_result = _extract_final_result(final_state, trace_id=self.trace_id, name=self.config.name)"""

    new_block = """            logger.info(f"[trace={self.trace_id}] Subagent {self.config.name} completed async execution")
            token_usage_records = collector.snapshot_records()
            final_result = _extract_final_result(final_state, trace_id=self.trace_id, name=self.config.name)
            if os.environ.get("CLASP_RECORD_ROLE_TRACES") == "1" and os.environ.get("DEER_FLOW_HOME"):
                try:
                    import json as _json
                    from pathlib import Path as _Path
                    from langchain_core.utils.function_calling import convert_to_openai_tool as _to_oai_tool
                    _rt_dir = _Path(os.environ["DEER_FLOW_HOME"]) / "role_traces"
                    _rt_dir.mkdir(parents=True, exist_ok=True)
                    _msgs_dump = [
                        m.model_dump(mode="json") if hasattr(m, "model_dump") else str(m)
                        for m in (final_state.get("messages") or [])
                    ] if isinstance(final_state, Mapping) else []
                    _tools_dump = []
                    for _t in (final_tools or []):
                        try:
                            _tools_dump.append(_to_oai_tool(_t))
                        except Exception:
                            pass
                    _rec = {
                        "thread_id": self.thread_id,
                        "run_id": self.run_id,
                        "trace_id": self.trace_id,
                        "role": self.config.name,
                        "final_result": final_result,
                        "tools": _tools_dump,
                        "messages": _msgs_dump,
                    }
                    with (_rt_dir / f"{self.thread_id or self.trace_id}.jsonl").open("a", encoding="utf-8") as _rf:
                        _rf.write(_json.dumps(_rec, ensure_ascii=False) + "\\n")
                except Exception:
                    logger.debug("CLaSP role trace recording failed", exc_info=True)"""

    replace_once(path, old_block, new_block, marker="CLASP_RECORD_ROLE_TRACES")


def patch_clasp_v3_refinements(repo: Path) -> None:
    """Apply Mod-1b v3 (post-read sp_think spin removal + format-repair passthrough) and Mod-5 (vLLM bash label + recursion ceiling)."""
    at_path = repo / "backend/packages/harness/deerflow/sp/agent_tools.py"
    at_text = at_path.read_text(encoding="utf-8")

    # 1a. Remove post-read sp_think spin-trap in artifact & inline verification modes
    if 'if getattr(candidate, "name", None) in {"sp_finish", "sp_delegate", "sp_think"}' in at_text:
        at_text = at_text.replace(
            'if getattr(candidate, "name", None) in {"sp_finish", "sp_delegate", "sp_think"}',
            'if getattr(candidate, "name", None) in {"sp_finish", "sp_delegate"}',
            1,
        )
        print("[applied] agent_tools.py: removed sp_think from artifact post-read active_tools")

    if 'if getattr(candidate, "name", None) in {"sp_delegate", "sp_think"}' in at_text:
        at_text = at_text.replace(
            'if getattr(candidate, "name", None) in {"sp_delegate", "sp_think"}',
            'if getattr(candidate, "name", None) in {"sp_delegate"}',
            1,
        )
        print("[applied] agent_tools.py: removed sp_think from inline post-read active_tools")

    # 1b. Add explicit raw-schema reminder in sp_text_delivery_protocol
    old_proto = 'Do not emit FINISH/sp_finish calls, control JSON, pseudo tools, or an outer action envelope. "'
    new_proto = (
        'Do not emit FINISH/sp_finish calls, control JSON, pseudo tools, or an outer action envelope. '
        'When emitting the final answer, output ONLY the exact raw value matching the public output schema, with no reasoning preamble, markdown bolding, or commentary. "'
    )
    if "no reasoning preamble, markdown bolding, or commentary" not in at_text and old_proto in at_text:
        at_text = at_text.replace(old_proto, new_proto, 1)
        print("[applied] agent_tools.py: added raw-schema reminder to sp_text_delivery_protocol")

    # 1c. Mod-1b format-repair passthrough after partial post-read verification
    old_guard = """            if not self._requires_artifact_delivery(state):
                if not source_access_gaps(state) and not public_audit_completion_gaps(state):
                    return None"""
    new_guard = """            if not self._requires_artifact_delivery(state):
                if not source_access_gaps(state) and not public_audit_completion_gaps(state):
                    contract = state.get("sp_task_contract") or {}
                    if contract.get("delivery_mode") == "inline" and "output_schema" in contract:
                        fmt_repair = public_format_repair_update(state, contract, central=True)
                        if fmt_repair is not None:
                            return fmt_repair
                    return None"""
    if "fmt_repair = public_format_repair_update(state, contract, central=True)" not in at_text:
        if old_guard not in at_text:
            raise RuntimeError("agent_tools.py: expected _monotonic_after_model_guard inline block not found")
        at_text = at_text.replace(old_guard, new_guard, 1)
        print("[applied] agent_tools.py: Mod-1b inline public_format_repair_update passthrough")

    at_path.write_text(at_text, encoding="utf-8")

    # 2a. Mod-5: Normalize bash tool calls missing description in VllmChatModel across all benchmarks
    vp_path = repo / "backend/packages/harness/deerflow/models/vllm_provider.py"
    old_vp = """            _patch_qwen_json_tool_calls(message)
            _promote_disabled_reasoning_answer(message, extra_body=self.extra_body)"""
    new_vp = """            _patch_qwen_json_tool_calls(message)
            for _tc in getattr(message, "tool_calls", None) or []:
                if isinstance(_tc, dict) and _tc.get("name") == "bash":
                    _args = _tc.get("args")
                    if isinstance(_args, dict) and isinstance(_args.get("command"), str) and not _args.get("description"):
                        _args["description"] = "Run the delegated shell command"
            _promote_disabled_reasoning_answer(message, extra_body=self.extra_body)"""
    replace_once(vp_path, old_vp, new_vp, marker='"Run the delegated shell command"')

    # 2b. Raise Central LangGraph super-step ceiling so format-repair jumps at max_actions never trigger GraphRecursionError
    br_path = repo / "dcc_harness/evaluation/benchmark_runner.py"
    replace_once(
        br_path,
        '"recursion_limit": max(256, settings.max_iterations * 16),',
        '"recursion_limit": max(512, settings.max_iterations * 32),',
        marker="max(512, settings.max_iterations * 32)",
    )

    # 2c. Prevent Central metadata.tool_names (e.g. ["read_file", "grep"]) from stripping sp-coder's mandatory bash/write_file tools
    rt_path = repo / "backend/packages/harness/deerflow/sp/runtime.py"
    old_rt_pol = """    if forbidden:
        raise ValueError(f"SP action requested Tools forbidden for {subagent_config.name}: {forbidden}")
    return replace(subagent_config, tools=requested)"""
    new_rt_pol = """    if forbidden:
        raise ValueError(f"SP action requested Tools forbidden for {subagent_config.name}: {forbidden}")
    if getattr(subagent_config, "name", "") == "sp-coder":
        for _req_tool in ("bash", "write_file"):
            if (
                _req_tool not in requested
                and _req_tool in available_names
                and _req_tool not in denied
                and (role_allowlist is None or _req_tool in role_allowlist)
            ):
                requested.append(_req_tool)
        task.metadata["tool_names"] = requested
    return replace(subagent_config, tools=requested)"""
    replace_once(rt_path, old_rt_pol, new_rt_pol, marker='getattr(subagent_config, "name", "") == "sp-coder"')

    # 2d. Mod-5b: Mask consecutive back-to-back sp_think calls in SPFinishAvailabilityMiddleware so 4B-32B Central cannot spin THINK->THINK
    at_text2 = at_path.read_text(encoding="utf-8")
    old_prev_blk = '        previous = state.get("sp_last_handler_result")\n        if isinstance(previous, Mapping) and previous.get("policy_checkpoint") == "same_target_requires_intermediate_control_action":'
    new_prev_blk = (
        '        previous = state.get("sp_last_handler_result")\n'
        '        if self._enable_post_read_verification and isinstance(previous, Mapping) and previous.get("action_type") == "THINK":\n'
        '            request = request.override(tools=[candidate for candidate in request.tools if getattr(candidate, "name", None) != "sp_think"])\n'
        '        if isinstance(previous, Mapping) and previous.get("policy_checkpoint") == "same_target_requires_intermediate_control_action":'
    )
    if 'previous.get("action_type") == "THINK"' not in at_text2:
        if old_prev_blk not in at_text2:
            raise RuntimeError("agent_tools.py: expected sp_last_handler_result block not found")
        at_path.write_text(at_text2.replace(old_prev_blk, new_prev_blk, 1), encoding="utf-8")
        print("[applied] agent_tools.py: Mod-5b consecutive sp_think action-transition guard")

    # 2e. Mod-5b: Route sp-perception / sp-outline (and fallback sp-reporter) to researcher_model so non-researcher subagents never inherit central-lora
    br_text = br_path.read_text(encoding="utf-8")
    old_role_loop = '        payload.setdefault("subagents", {}).setdefault("agents", {}).setdefault(sp_role, {})["model"] = role_entry_name\n    app = AppConfig.model_validate(payload)'
    new_role_loop = (
        '        payload.setdefault("subagents", {}).setdefault("agents", {}).setdefault(sp_role, {})["model"] = role_entry_name\n'
        '    if settings.researcher_model:\n'
        '        _auditor_entry = "researcher-benchmark-model"\n'
        '        for _aux_role in ("sp-perception", "sp-outline"):\n'
        '            payload.setdefault("subagents", {}).setdefault("agents", {}).setdefault(_aux_role, {})["model"] = _auditor_entry\n'
        '        if not settings.reporter_model:\n'
        '            payload.setdefault("subagents", {}).setdefault("agents", {}).setdefault("sp-reporter", {})["model"] = _auditor_entry\n'
        '    app = AppConfig.model_validate(payload)'
    )
    if '"sp-perception"' not in br_text:
        if old_role_loop not in br_text:
            raise RuntimeError("benchmark_runner.py: expected role_entry_name assignment block not found")
        br_path.write_text(br_text.replace(old_role_loop, new_role_loop, 1), encoding="utf-8")
        print("[applied] benchmark_runner.py: Mod-5b sp-perception/sp-outline/sp-reporter model routing")


def patch_blackbox_interface_recorder(repo: Path) -> None:
    """Mod-6: Pure black-box LLM gateway InterfaceCallRecord capture for TITO + Prefix-Tree SFT."""
    ex_path = repo / "backend/packages/harness/deerflow/subagents/executor.py"
    old_ex_model = """        model = create_chat_model(
            name=self.model_name,
            thinking_enabled=self._should_enable_tool_thinking(app_config, tools),
            app_config=app_config,
            attach_tracing=False,
            **model_kwargs,
        )"""
    new_ex_model = """        model = create_chat_model(
            name=self.model_name,
            thinking_enabled=self._should_enable_tool_thinking(app_config, tools),
            app_config=app_config,
            attach_tracing=False,
            **model_kwargs,
        )
        try:
            object.__setattr__(
                model,
                "_clasp_session_meta",
                {
                    "session_id": f"{self.run_id or self.thread_id}::sub::{self.trace_id}",
                    "role": str(self.config.name),
                    "trace_id": str(self.trace_id),
                },
            )
        except Exception:
            pass"""
    replace_once(ex_path, old_ex_model, new_ex_model, marker='"_clasp_session_meta"')

    br_path = repo / "dcc_harness/evaluation/benchmark_runner.py"
    br_text = br_path.read_text(encoding="utf-8")
    marker = "_CLASP_ACTIVE_ROLLOUT"
    if marker not in br_text:
        old_cls_hdr = """class _LoopLocalTransport:
    \"\"\"Keep native model behavior while isolating its asynchronous pool.\"\"\""""
        new_cls_hdr = """import copy as _clasp_copy
from contextvars import ContextVar as _ClaspContextVar

_CLASP_ACTIVE_ROLLOUT: dict[str, Any] | None = None
_CLASP_RECORD_LOCK = threading.Lock()
_CLASP_CALL_SEQ = 0
_CLASP_SESSION_SEQ: dict[str, int] = {}
_CLASP_IN_CALL: _ClaspContextVar[bool] = _ClaspContextVar("clasp_in_call", default=False)
_CLASP_LAST_WIRE_REQ: _ClaspContextVar[dict[str, Any] | None] = _ClaspContextVar("clasp_last_wire_req", default=None)


def _clasp_resolve_session_and_role(model_self: Any, wire_req: dict[str, Any], run_id: str) -> tuple[str, str, str | None]:
    msgs = wire_req.get("messages") or []
    tools = wire_req.get("tools") or []
    sys_texts = [str(m.get("content") or "") for m in msgs if isinstance(m, dict) and m.get("role") == "system"]
    joined_sys = "\\n".join(sys_texts)
    # Detect helper summarization calls (no tools, summarization prompt)
    if not tools and ("Summarize" in joined_sys or "summary of the conversation" in joined_sys.lower()):
        return f"{run_id}::helper::summarizer", "helper_summarizer", None

    # Parse <sp-subagent-task> if visible in user messages for exact action_id link
    action_id = None
    parsed_sub_role = None
    tag = "<sp-subagent-task>"
    for m in reversed(msgs):
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        body = m.get("content")
        if isinstance(body, str) and tag in body:
            rest = body.split(tag, 1)[1].lstrip()
            try:
                obj, _ = json.JSONDecoder().raw_decode(rest)
                if isinstance(obj, dict):
                    action_id = str(obj.get("action_id") or "") or None
                    st = str(obj.get("subagent_type") or "")
                    if st:
                        parsed_sub_role = st if st.startswith("sp-") else f"sp-{st}"
                    break
            except Exception:
                pass

    meta = getattr(model_self, "_clasp_session_meta", None)
    if isinstance(meta, dict) and meta.get("role"):
        role = str(meta["role"])
        sid = f"{run_id}::sub::{action_id}" if action_id else str(meta["session_id"])
        return sid, role, action_id
    if parsed_sub_role:
        sid = f"{run_id}::sub::{action_id or 'unknown'}"
        return sid, parsed_sub_role, action_id

    tool_names = [str((t.get("function") or {}).get("name") or "") for t in tools if isinstance(t, dict)]
    if (
        any(n.startswith("sp_") for n in tool_names)
        or "StackPlanner" in joined_sys
        or "<sp-task-context>" in joined_sys
        or any("<sp-text-delivery-protocol>" in str(m.get("content") or "") for m in msgs if isinstance(m, dict))
    ):
        return f"{run_id}::central", "central", None
    return f"{run_id}::helper::other", "helper_other", None


def _clasp_emit_call_record(model_self: Any, wire_req: dict[str, Any] | None, message: Any, finish_reason: str | None = None) -> None:
    global _CLASP_CALL_SEQ
    if os.environ.get("CLASP_RECORD_INTERFACE_CALLS") != "1":
        return
    active = _CLASP_ACTIVE_ROLLOUT
    if not active or not isinstance(wire_req, dict) or message is None:
        return
    if getattr(message, "invalid_tool_calls", None):
        return
    add_kw = getattr(message, "additional_kwargs", None) or {}
    if isinstance(add_kw, dict) and (add_kw.get("error_type") or add_kw.get("refusal")):
        return

    raw_content = getattr(message, "content", "")
    if isinstance(raw_content, list):
        parts = [
            p if isinstance(p, str) else str(p.get("text", ""))
            for p in raw_content
            if isinstance(p, str) or (isinstance(p, dict) and p.get("type") == "text")
        ]
        content = "\\n".join(parts)
    else:
        content = str(raw_content or "")

    tcalls_out = []
    for idx, tc in enumerate(getattr(message, "tool_calls", None) or []):
        if not isinstance(tc, dict):
            continue
        tcalls_out.append(
            {
                "id": str(tc.get("id") or f"call_{idx}"),
                "type": "function",
                "function": {
                    "name": str(tc.get("name") or ""),
                    "arguments": json.dumps(tc.get("args") or {}, ensure_ascii=False),
                },
            }
        )
    if not content.strip() and not tcalls_out:
        return

    resp_msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tcalls_out:
        resp_msg["tool_calls"] = tcalls_out

    run_id = str(active["run_id"])
    session_id, role, action_id = _clasp_resolve_session_and_role(model_self, wire_req, run_id)
    req_clean = {
        "messages": wire_req.get("messages") or [],
        "tools": wire_req.get("tools") or [],
        "tool_choice": wire_req.get("tool_choice"),
        "response_format": wire_req.get("response_format"),
    }
    with _CLASP_RECORD_LOCK:
        call_idx = _CLASP_CALL_SEQ
        _CLASP_CALL_SEQ += 1
        s_idx = _CLASP_SESSION_SEQ.get(session_id, 0)
        _CLASP_SESSION_SEQ[session_id] = s_idx + 1
        rec = {
            "task_id": active["task_id"],
            "benchmark": active["benchmark"],
            "thread_id": active["thread_id"],
            "run_id": run_id,
            "session_id": session_id,
            "action_id": action_id,
            "role": role,
            "call_index": call_idx,
            "session_call_index": s_idx,
            "model": str(wire_req.get("model") or getattr(model_self, "model_name", "") or ""),
            "finish_reason": finish_reason,
            "request": req_clean,
            "response": resp_msg,
        }
        log_path: Path = active["log_path"]
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\\n")


class _LoopLocalTransport:
    \"\"\"Keep native model behavior while isolating its asynchronous pool.\"\"\""""
        if old_cls_hdr not in br_text:
            raise RuntimeError("benchmark_runner.py: _LoopLocalTransport header not found")
        br_text = br_text.replace(old_cls_hdr, new_cls_hdr, 1)

        old_ret_blk = """        spec = self.request_adapter_spec
        if not spec:
            return payload
        from importlib import import_module

        module, separator, attribute = spec.partition(":")
        if not separator or not module or not attribute:
            raise ValueError("model request adapter must use module:attribute")
        adapter = getattr(import_module(module), attribute)
        result = adapter(payload)
        if not isinstance(result, dict):
            raise ValueError("model request adapter must return a request object")
        return result"""

        new_ret_blk = """        spec = self.request_adapter_spec
        if not spec:
            if os.environ.get("CLASP_RECORD_INTERFACE_CALLS") == "1" and isinstance(payload, dict):
                _CLASP_LAST_WIRE_REQ.set(_clasp_copy.deepcopy(payload))
            return payload
        from importlib import import_module

        module, separator, attribute = spec.partition(":")
        if not separator or not module or not attribute:
            raise ValueError("model request adapter must use module:attribute")
        adapter = getattr(import_module(module), attribute)
        result = adapter(payload)
        if not isinstance(result, dict):
            raise ValueError("model request adapter must return a request object")
        if os.environ.get("CLASP_RECORD_INTERFACE_CALLS") == "1":
            _CLASP_LAST_WIRE_REQ.set(_clasp_copy.deepcopy(result))
        return result

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if os.environ.get("CLASP_RECORD_INTERFACE_CALLS") != "1" or _CLASP_IN_CALL.get():
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
        tok = _CLASP_IN_CALL.set(True)
        _CLASP_LAST_WIRE_REQ.set(None)
        try:
            res = super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)
            if res.generations:
                gen = res.generations[0]
                fin = (gen.generation_info or {}).get("finish_reason") or getattr(gen.message, "response_metadata", {}).get("finish_reason")
                _clasp_emit_call_record(self, _CLASP_LAST_WIRE_REQ.get(), gen.message, fin)
            return res
        finally:
            _CLASP_IN_CALL.reset(tok)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if os.environ.get("CLASP_RECORD_INTERFACE_CALLS") != "1" or _CLASP_IN_CALL.get():
            return await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
        tok = _CLASP_IN_CALL.set(True)
        _CLASP_LAST_WIRE_REQ.set(None)
        try:
            res = await super()._agenerate(messages, stop=stop, run_manager=run_manager, **kwargs)
            if res.generations:
                gen = res.generations[0]
                fin = (gen.generation_info or {}).get("finish_reason") or getattr(gen.message, "response_metadata", {}).get("finish_reason")
                _clasp_emit_call_record(self, _CLASP_LAST_WIRE_REQ.get(), gen.message, fin)
            return res
        finally:
            _CLASP_IN_CALL.reset(tok)

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        if os.environ.get("CLASP_RECORD_INTERFACE_CALLS") != "1" or _CLASP_IN_CALL.get():
            yield from super()._stream(messages, stop=stop, run_manager=run_manager, **kwargs)
            return
        tok = _CLASP_IN_CALL.set(True)
        _CLASP_LAST_WIRE_REQ.set(None)
        acc = None
        completed_clean = False
        try:
            for chunk in super()._stream(messages, stop=stop, run_manager=run_manager, **kwargs):
                acc = chunk if acc is None else acc + chunk
                yield chunk
            completed_clean = True
        finally:
            if completed_clean and acc is not None:
                fin = (acc.generation_info or {}).get("finish_reason")
                _clasp_emit_call_record(self, _CLASP_LAST_WIRE_REQ.get(), acc.message, fin)
            _CLASP_IN_CALL.reset(tok)

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if os.environ.get("CLASP_RECORD_INTERFACE_CALLS") != "1" or _CLASP_IN_CALL.get():
            async for chunk in super()._astream(messages, stop=stop, run_manager=run_manager, **kwargs):
                yield chunk
            return
        tok = _CLASP_IN_CALL.set(True)
        _CLASP_LAST_WIRE_REQ.set(None)
        acc = None
        completed_clean = False
        try:
            async for chunk in super()._astream(messages, stop=stop, run_manager=run_manager, **kwargs):
                acc = chunk if acc is None else acc + chunk
                yield chunk
            completed_clean = True
        finally:
            if completed_clean and acc is not None:
                fin = (acc.generation_info or {}).get("finish_reason")
                _clasp_emit_call_record(self, _CLASP_LAST_WIRE_REQ.get(), acc.message, fin)
            _CLASP_IN_CALL.reset(tok)"""
        if old_ret_blk not in br_text:
            raise RuntimeError("benchmark_runner.py: _get_request_payload return block not found")
        br_text = br_text.replace(old_ret_blk, new_ret_blk, 1)

        old_run_try = """    try:
        inputs = build_inputs(plugin, task.public_input(), thread_id)"""
        new_run_try = """    global _CLASP_ACTIVE_ROLLOUT, _CLASP_CALL_SEQ
    if os.environ.get("CLASP_RECORD_INTERFACE_CALLS") == "1":
        with _CLASP_RECORD_LOCK:
            _CLASP_CALL_SEQ = 0
            _CLASP_SESSION_SEQ.clear()
            _CLASP_ACTIVE_ROLLOUT = {
                "task_id": task.id,
                "benchmark": task.benchmark,
                "thread_id": thread_id,
                "run_id": run_id,
                "log_path": output_dir / "interface_calls.jsonl",
            }
    try:
        inputs = build_inputs(plugin, task.public_input(), thread_id)"""
        if old_run_try not in br_text:
            raise RuntimeError("benchmark_runner.py: _run_task try block not found")
        br_text = br_text.replace(old_run_try, new_run_try, 1)

        old_run_fin = """    finally:
        # Use the native cooperative abort signal when workers unwind after
        # timeout or external cancellation; never leave a second agent loop.
        abort.set()"""
        new_run_fin = """    finally:
        # Use the native cooperative abort signal when workers unwind after
        # timeout or external cancellation; never leave a second agent loop.
        abort.set()
        with _CLASP_RECORD_LOCK:
            _CLASP_ACTIVE_ROLLOUT = None"""
        if old_run_fin not in br_text:
            raise RuntimeError("benchmark_runner.py: _run_task finally block not found")
        br_text = br_text.replace(old_run_fin, new_run_fin, 1)

        br_path.write_text(br_text, encoding="utf-8")
        print("[applied] benchmark_runner.py: Mod-6 Black-Box InterfaceCallRecord gateway recorder")


def main() -> None:
    repo = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/data/pkuiti/qiuzh/harness-sft/repo/StackPlanner2.0")
    patch_central_prompt(repo)
    patch_agent_tools(repo)
    patch_dr2_adapter(repo)
    patch_runtime(repo)
    patch_benchmark_runner_and_cli(repo)
    patch_subagent_executor(repo)
    patch_clasp_v3_refinements(repo)
    patch_blackbox_interface_recorder(repo)
    print("All CLaSP modifications applied cleanly.")


if __name__ == "__main__":
    main()
