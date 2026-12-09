"""One opt-in, same-run correction for a failed or missing structured submission."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from deerflow.config.token_budget_config import TokenBudgetConfig

_REPAIR = (
    "[HOST TOOL ARGUMENT REPAIR] The previous report_submit_outline call never executed because its arguments were invalid JSON. "
    "Correct only that submission once. Preserve all requirements, nodes, evidence, locators and gaps; do not re-plan, shorten the tree, "
    "read materials, search, or register new research. Return exactly one report_submit_outline tool call with valid JSON arguments. "
    "The host will validate it normally; do not claim a file was written before the tool succeeds."
)
_MISSING_SUBMISSION = (
    "[HOST MISSING OUTLINE SUBMISSION] This Outline task has not submitted a validated outline. "
    "Your completed response did not deliver a tree. Continue this SAME task once, using the original contract, "
    "any accepted tree, registered research and exact evidence already in this conversation. Do not restart planning, read materials, "
    "search, or register new research. Submit the complete consolidated tree with exactly one report_submit_outline "
    "tool call, preserving requirements, nodes, evidence, locators and required gap outcomes. The host will perform "
    "all normal validation; do not claim a file exists or a gap is resolved before validation succeeds. "
    "Then return the normal compact file-delivery envelope using the tool's actual returned tree_path."
)
_REGISTER_BEFORE_SUBMISSION = (
    "[HOST REQUIRED RESEARCH REGISTRATION] The original initial-plan contract requires the fixed supplementary-research round, "
    "but no successful registration exists yet. Continue this SAME task with the full original request and checked evidence. "
    "Use report_register_research_request once to register the actual writing-related needs together. "
    "Do not invent needs, skip research, restart planning, or claim a tree was submitted. "
    "Then attach the returned gap ids and submit the complete original-contract tree with report_submit_outline. "
    "Preserve every requirement, node, argument, conclusion, evidence locator and budget. Native validation remains authoritative."
)
_SOURCE_FIX = (
    "[HOST SOURCE CORRECTION] Correct the reported material/source identifiers once, using the existing catalog and candidate. "
    "No reads, searches or re-planning. Preserve nodes and useful content; never invent material IDs or line ranges. "
    "Submit one complete report_submit_outline call. A second identifier failure ends this correction; do not repeat it."
)
_EMPTY_TREE_FIX = (
    "[HOST EMPTY TREE CORRECTION] The submitted tree has no requirements or nodes. That rejected placeholder was the original submission; "
    "it has not consumed your correction opportunity. Make one additional report_submit_outline call NOW with the complete corrected tree, "
    "using the complete accepted tree already supplied in report_packet and this conversation as the baseline. "
    "Preserve its original requirements, node IDs, evidence, locators and gap outcomes; apply the assigned consolidation. "
    "Do not submit a placeholder, re-plan, read materials, search or register research. "
    "Return exactly one report_submit_outline call with the complete corrected tree. "
    "Existing budgets and cancellation still apply. A failed correction ends this attempt; do not retry it."
)
_FINISH = "[HOST SUBMISSION ACK] No further tools are available. Return the compact normal file-delivery JSON envelope using the actual submission result. Do not re-plan or collect evidence."
_SCHEMA_FIX = (
    "[HOST SUBMISSION VALIDATION] The corrective submission reached the normal tool, which returned tree validation errors. "
    "For a budget-only error with candidate_budget_patch feedback, use report_patch_outline_budget with the offered hashes and node_budgets. "
    "Otherwise correct only the reported fields and resubmit report_submit_outline. Preserve node IDs, requirements, facts and evidence. "
    "Node choices apply only to current Writer drafts, never to outline nodes in general. "
    "Use the native diagnostic's current-draft IDs; if it reports no current drafts, omit keep_nodes, rewrite_nodes and drop_nodes "
    "or use empty lists, while preserving all outline nodes in tree.nodes. "
    "Do not re-plan, read materials, search, register research, or invent sources/locators. Existing run budgets still apply. "
    "After validation succeeds, return the compact file-delivery envelope."
)


class InvalidToolCallRepairMiddleware(AgentMiddleware):
    """Keep original invalid calls in state; sanitize only provider-bound copies.

    A jump re-enters the existing model node, so usage, graph steps, cancellation
    and guard middleware stay in the same run. No parser guesses or tool replay.
    """

    def __init__(
        self,
        *,
        budget: TokenBudgetConfig | None = None,
        output_limit: int = 32768,
        tool_limit: int = 50,
        aborted: Callable[[], bool] | None = None,
        bound_source_correction: bool = False,
        require_outline_submission: bool = False,
        require_research_registration: bool = False,
    ):
        super().__init__()
        self.budget = budget
        self.output_limit = output_limit
        self.tool_limit = tool_limit
        self.aborted = aborted or (lambda: False)
        self.bound_source_correction = bound_source_correction
        self.require_outline_submission = require_outline_submission
        self.registration_needed = require_research_registration
        self.validated_outline_submission = False
        self.repair_kind = "invalid_arguments"
        self.repair_instruction = _REPAIR
        self.source_corrections = 0
        self.source_fix = False
        self.empty_tree_correction = False
        self.empty_tree_pending = False
        self.used = False
        self.pending = False
        self.correcting = False
        self.finish_only = False
        self.schema_fix = False
        self.candidate_budget_patch = False
        self.failed = False
        self.events: list[dict[str, Any]] = []

    def _budget_allows(self, messages, last):
        if sum(isinstance(item, ToolMessage) for item in messages) >= self.tool_limit:
            return False
        if not self.budget or not self.budget.enabled:
            return True
        usage = {key: sum(int((item.usage_metadata or {}).get(key, 0)) for item in messages if isinstance(item, AIMessage)) for key in ("input_tokens", "output_tokens", "total_tokens")}
        last_usage = last.usage_metadata or {}
        # Admit the next correction against the existing remaining budget.
        # Later schema feedback/acknowledgement calls retain the native guard;
        # do not reserve several hypothetical maximum completions up front.
        next_input = int(last_usage.get("input_tokens", 0)) + int(last_usage.get("output_tokens", 0)) + 2048
        limits = [("total_tokens", self.budget.max_tokens, next_input + self.output_limit)]
        if self.budget.max_input_tokens:
            limits.append(("input_tokens", self.budget.max_input_tokens, next_input))
        if self.budget.max_output_tokens:
            limits.append(("output_tokens", self.budget.max_output_tokens, self.output_limit))
        return all(usage[key] + reserve < limit * self.budget.hard_stop_threshold for key, limit, reserve in limits)

    def _failed_reply(self, last, reason):
        self.failed = True
        self.finish_only = True
        self.events.append({"status": reason})
        if not last.tool_calls:
            return None
        # A correction is not allowed to trigger any additional business tools.
        extra = {key: value for key, value in last.additional_kwargs.items() if key not in {"tool_calls", "function_call"}}
        blocked = last.model_copy(update={"content": "[TOOL ARGUMENT REPAIR FAILED] " + reason, "tool_calls": [], "additional_kwargs": extra})
        return {"messages": [blocked]}

    def _after(self, state):
        messages = state.get("messages", [])
        last = messages[-1] if messages else None
        if not isinstance(last, AIMessage):
            return None
        if "FORCED STOP" in str(last.content) or "TOKEN BUDGET EXCEEDED" in str(last.content):
            self.correcting = False
            if self.empty_tree_pending:
                self.empty_tree_pending = self.schema_fix = False
                self.finish_only = True
            self.events.append({"status": "stopped_existing_guard"})
            return None
        if self.empty_tree_pending:
            self.empty_tree_pending = self.schema_fix = False
            self.finish_only = True
            if last.invalid_tool_calls or len(last.tool_calls) != 1 or last.tool_calls[0]["name"] != "report_submit_outline":
                return self._failed_reply(last, "invalid_empty_tree_correction")
            self.events.append({"status": "empty_tree_correction_generated"})
            return None
        if self.correcting:
            self.correcting = False
            self.finish_only = not self.registration_needed
            expected = "report_register_research_request" if self.registration_needed else "report_submit_outline"
            if last.invalid_tool_calls or len(last.tool_calls) != 1 or last.tool_calls[0]["name"] != expected:
                return self._failed_reply(last, "invalid_correction")
            self.events.append({"status": "valid_call_generated"})
            return None
        if self.finish_only and last.tool_calls:
            return self._failed_reply(last, "unexpected_tool_after_correction")
        if self.schema_fix and self.used:
            if last.invalid_tool_calls:
                return self._failed_reply(last, "invalid_arguments_after_correction")
            allowed = {"report_submit_outline"} | ({"report_patch_outline_budget"} if self.candidate_budget_patch else set())
            if last.tool_calls and (len(last.tool_calls) != 1 or last.tool_calls[0]["name"] not in allowed):
                return self._failed_reply(last, "unexpected_tool_during_validation")
            return None
        if self.used or last.tool_calls:
            return None
        missing = self.require_outline_submission and not self.validated_outline_submission and not last.invalid_tool_calls
        if missing:
            try:
                final = json.loads(last.content)
            except (TypeError, ValueError):
                final = None
            # Real failure/HITL/guard envelopes retain their ordinary handling.
            # A generic non-delivery reply (as in the observed proceed/notes
            # response) is a premature completion, not evidence of a saved tree.
            if isinstance(final, dict) and (final.get("status") not in (None, "completed") or final.get("stop_reason")):
                return None
        if missing:
            invalid = None
        elif len(last.invalid_tool_calls) == 1:
            invalid = last.invalid_tool_calls[0]
            if invalid.get("name") != "report_submit_outline" or not invalid.get("args"):
                return None
        else:
            return None
        if self.aborted():
            return None
        finish = last.response_metadata.get("finish_reason")
        if finish in {"length", "max_tokens"} or int((last.usage_metadata or {}).get("output_tokens", 0)) >= self.output_limit:
            self.events.append({"status": "skipped_output_limit"})
            return None
        if "FORCED STOP" in str(last.content) or not self._budget_allows(messages, last):
            self.events.append({"status": "skipped_budget"})
            return None
        event = {"status": "correction_requested", "tool": "report_submit_outline"}
        if missing:
            self.repair_kind = "missing_outline_submission"
            self.repair_instruction = _REGISTER_BEFORE_SUBMISSION if self.registration_needed else _MISSING_SUBMISSION
            event["reason"] = self.repair_kind
        else:
            event["tool_call_id"] = invalid.get("id")
            try:
                json.loads(invalid["args"])
            except json.JSONDecodeError as exc:
                event.update(error=exc.msg, line=exc.lineno, column=exc.colno, position=exc.pos)
            except (TypeError, ValueError):
                event["error"] = "Arguments must be one valid JSON object"
        if self.registration_needed:
            self.repair_instruction = _REGISTER_BEFORE_SUBMISSION
        self.events.append(event)
        self.used = self.pending = True
        diagnostic = {key: value for key, value in event.items() if key not in {"status", "tool_call_id"}}
        # This is host feedback, not a new user request. Preserve the native
        # injected-message marker through InputSanitizationMiddleware so the
        # provider adapter can recognize the scoped correction instruction.
        return {
            "messages": [
                HumanMessage(
                    content=self.repair_instruction + "\nHost diagnostic: " + json.dumps(diagnostic, ensure_ascii=False),
                    additional_kwargs={"hide_from_ui": True},
                )
            ],
            "jump_to": "model",
        }

    @hook_config(can_jump_to=["model"])
    def after_model(self, state, runtime):
        return self._after(state)

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state, runtime):
        return self._after(state)

    def prepare_request(self, request):
        if not self.used:
            return request
        if self.empty_tree_pending:
            last = next((item for item in reversed(request.messages) if isinstance(item, AIMessage)), AIMessage(content=""))
            stopped = "FORCED STOP" in str(last.content) or "TOKEN BUDGET EXCEEDED" in str(last.content)
            if self.aborted() or stopped or not self._budget_allows(request.messages, last):
                self.empty_tree_pending = self.schema_fix = False
                self.finish_only = True
                self.events.append({"status": "empty_tree_correction_skipped_guard"})
        messages = []
        for message in request.messages:
            if isinstance(message, AIMessage) and message.invalid_tool_calls and not message.tool_calls:
                # Invalid calls are never sent back as executable provider tool
                # messages. Keep the exact failed proposal as assistant text;
                # the unmodified original remains in the run's captured state.
                raw = "\n\n".join(str(item.get("args") or "") for item in message.invalid_tool_calls)
                extra = {key: value for key, value in message.additional_kwargs.items() if key not in {"tool_calls", "function_call"}}
                message = message.model_copy(update={"content": "[Unexecuted invalid tool arguments]\n" + raw, "invalid_tool_calls": [], "additional_kwargs": extra})
            messages.append(message)
        if self.empty_tree_pending:
            instruction = _EMPTY_TREE_FIX
        else:
            instruction = self.repair_instruction if self.pending else _SOURCE_FIX if self.source_fix else _SCHEMA_FIX if self.schema_fix else _FINISH
        if messages and isinstance(messages[0], SystemMessage):
            messages[0] = messages[0].model_copy(update={"content": str(messages[0].content) + "\n\n" + instruction})
        else:
            messages.insert(0, SystemMessage(content=instruction))
        allowed = {"report_register_research_request"} if self.pending and self.registration_needed else {"report_submit_outline"}
        if self.schema_fix and not self.pending and not self.empty_tree_pending and self.candidate_budget_patch:
            allowed.add("report_patch_outline_budget")
        tools = [item for item in request.tools or [] if (item.get("name") if isinstance(item, dict) else getattr(item, "name", "")) in allowed] if self.pending or self.schema_fix else []
        if self.pending:
            self.pending = False
            self.correcting = True
        if self.empty_tree_pending and tools:
            return request.override(messages=messages, tools=tools, tool_choice="required")
        return request.override(messages=messages, tools=tools)

    def wrap_model_call(self, request, handler):
        return handler(self.prepare_request(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self.prepare_request(request))

    def _submission_result(self, request, response):
        if request.tool_call.get("name") == "report_register_research_request":
            try:
                registration = json.loads(response.content)
            except (ValueError, TypeError, AttributeError):
                registration = None
            rows = registration.get("registered") if isinstance(registration, dict) else None
            successful = isinstance(rows, list) and bool(rows) and all(isinstance(row, dict) and row.get("gap_id") for row in rows) and not registration.get("error")
            needed = self.registration_needed
            if successful:
                self.registration_needed = False
            if self.used and needed:
                # Registration succeeded, but no tree has been submitted yet.
                # Keep the next native submission in this same correction;
                # tree-validation feedback would describe an event that never
                # happened and could send the model back into planning.
                self.schema_fix = False
                self.pending = successful
                if successful:
                    self.repair_instruction = _MISSING_SUBMISSION
                self.finish_only = not successful
                self.failed = not successful
                self.events.append({"status": "required_research_registered" if successful else "required_research_registration_failed"})
            return response
        if request.tool_call.get("name") not in {"report_submit_outline", "report_patch_outline_budget"}:
            return response
        try:
            payload = json.loads(response.content)
        except (ValueError, TypeError, AttributeError):
            if self.empty_tree_correction:
                self.failed = self.finish_only = True
                self.empty_tree_pending = self.source_fix = self.schema_fix = self.pending = False
                self.events.append({"status": "empty_tree_correction_failed"})
            return response
        if isinstance(payload, dict) and payload.get("saved") is True and payload.get("validation_ok") is True:
            self.validated_outline_submission = True
        if self.empty_tree_correction:
            valid = isinstance(payload, dict) and payload.get("validation_ok") is True
            self.failed = not valid
            self.finish_only = True
            self.empty_tree_pending = self.source_fix = self.schema_fix = self.pending = False
            self.events.append({"status": "submission_validated" if valid else "empty_tree_correction_failed"})
            return response
        empty_tree = (
            isinstance(payload, dict)
            and payload.get("error") == "invalid_outline_tree"
            and any(marker in str(payload.get("detail", "")) for marker in ("tree.requirements must contain at least one original user requirement", "tree.nodes must contain at least one node"))
        )
        if self.bound_source_correction and empty_tree:
            self.used = self.empty_tree_correction = self.empty_tree_pending = self.schema_fix = True
            self.source_fix = self.pending = self.finish_only = False
            self.events.append({"status": "empty_tree_correction_requested"})
            return response
        self.candidate_budget_patch = isinstance(payload, dict) and isinstance(payload.get("candidate_budget_patch"), dict)
        if (self.bound_source_correction or request.tool_call.get("name") == "report_patch_outline_budget") and isinstance(payload, dict) and payload.get("validation_ok") is True:
            self.used = self.finish_only = True
            self.source_fix = self.schema_fix = self.pending = False
            self.events.append({"status": "submission_validated", "validation_ok": True})
            return response
        source_error = isinstance(payload, dict) and payload.get("error") == "invalid_outline_tree" and any(marker in str(payload.get("detail", "")) for marker in ("evidence source_ids", "unknown material", ".source_ids"))
        if self.bound_source_correction and source_error:
            self.used = True
            if self.source_corrections >= 1:
                self.failed = self.finish_only = True
                self.source_fix = self.schema_fix = self.pending = False
                self.events.append({"status": "source_correction_exhausted"})
            else:
                self.source_corrections += 1
                self.source_fix = self.schema_fix = True
                self.finish_only = False
                self.events.append({"status": "source_correction_requested"})
            return response
        if not self.used:
            return response
        self.source_fix = False
        # Both failures are native submission validation. Node-choice errors
        # happen before a tree is staged, so they must not enter the success
        # acknowledgement phase and remove the resubmission tool.
        self.schema_fix = isinstance(payload, dict) and payload.get("error") in {
            "invalid_outline_tree",
            "invalid_node_choices",
        }
        self.finish_only = not self.schema_fix
        if self.schema_fix:
            self.events.append({"status": "normal_schema_feedback", "detail": str(payload.get("detail", ""))[:1000]})
        else:
            self.events.append({"status": "submission_validated", "validation_ok": payload.get("validation_ok") if isinstance(payload, dict) else None})
        return response

    def wrap_tool_call(self, request, handler):
        return self._submission_result(request, handler(request))

    async def awrap_tool_call(self, request, handler):
        return self._submission_result(request, await handler(request))

    def consume_stop_reason(self, run_id=None):
        reason = ("outline_delivery_repair_failed" if self.repair_kind == "missing_outline_submission" else "tool_argument_repair_failed") if self.failed else None
        self.failed = False
        return reason
