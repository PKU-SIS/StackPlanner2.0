"""Bounded recovery for stalled StackPlanner CentralAgent model calls."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, override

from langchain.agents import AgentState
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ModelCallResult, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage

logger = logging.getLogger(__name__)

_RAW_TOOL_BLOCK = re.compile(r"(?ms)^[ ]{0,3}<tool_call>\s*(\{.*?)(?:</tool_call>|\Z)")
_SP_TOOL_NAME = re.compile(r'"name"\s*:\s*"(sp_[A-Za-z0-9_]+)"')


def _unparsed_sp_tool_names(content: Any) -> set[str]:
    """Recognize public parser fallbacks; never repair or execute their JSON."""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "".join(
            item if isinstance(item, str) else item.get("text", "")
            for item in content
            if isinstance(item, str) or isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
        )
    else:
        return set()
    if "<tool_call>" not in text:
        return set()
    # Documentation can contain literal protocol examples. Exclude fenced
    # code, and require a raw tag at the start of an unquoted, non-code line.
    visible = []
    fence = ""
    for line in text.splitlines(keepends=True):
        marker = re.match(r"^[ ]{0,3}(`{3,}|~{3,})", line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not line[marker.end():].strip():
                fence = ""
            visible.append("\n")
        elif marker:
            fence = marker[1]
            visible.append("\n")
        else:
            visible.append(line)
    names = set()
    for block in _RAW_TOOL_BLOCK.finditer("".join(visible)):
        name = _SP_TOOL_NAME.search(block[1])
        if name:
            names.add(name[1])
    return names


class SPCentralModelTimeout(TimeoutError):
    """Raised only when both the initial Central request and its retry stall."""


class SPCentralEmptyResponse(RuntimeError):
    """Raised when Central returns neither text nor an SP control action."""

    def __init__(self, message: str, *, requires_more_tokens: bool = False) -> None:
        super().__init__(message)
        self.requires_more_tokens = requires_more_tokens


class SPCentralInvalidToolCall(RuntimeError):
    """Raised for malformed, truncated or unparsed Central SP actions."""

    def __init__(self, message: str, *, requires_more_tokens: bool = True, tool_names: set[str] | None = None) -> None:
        super().__init__(message)
        self.requires_more_tokens = requires_more_tokens
        self.tool_names = frozenset(
            name for name in (tool_names or ()) if re.fullmatch(r"sp_[A-Za-z0-9_]+", name)
        )


class SPCentralResilienceMiddleware(AgentMiddleware[AgentState]):
    """Prevent one stalled Central request from consuming the whole run.

    The middleware is installed only on the SP CentralAgent. It never adds an
    ordinary tool and never changes the subagent execution path. After one
    failed retry it emits one synthetic ``sp_think`` control action, allowing
    the existing SP loop to make another decision without an unbounded retry.
    """

    state_schema = AgentState

    def __init__(
        self,
        *,
        initial_timeout_seconds: float = 90.0,
        retry_timeout_seconds: float = 60.0,
        retry_max_tokens: int = 2048,
    ) -> None:
        super().__init__()
        if initial_timeout_seconds <= 0 or retry_timeout_seconds <= 0:
            raise ValueError("Central request timeouts must be positive")
        if retry_max_tokens <= 0:
            raise ValueError("Central retry max tokens must be positive")
        self.initial_timeout_seconds = float(initial_timeout_seconds)
        self.retry_timeout_seconds = float(retry_timeout_seconds)
        self.retry_max_tokens = int(retry_max_tokens)
        # Keep one bounded recovery checkpoint for the initial decision and
        # one for a later decision after delegated work.  A single global
        # flag used to make the first recovery consume the only fallback and
        # left post-delegation Central calls unprotected.
        self._fallback_runs: set[tuple[str, str]] = set()
        self._lock = threading.Lock()

    @staticmethod
    def _context(request: ModelRequest) -> Mapping[str, Any]:
        runtime = getattr(request, "runtime", None)
        context = getattr(runtime, "context", None)
        return context if isinstance(context, Mapping) else {}

    def _is_initial_central_call(self, request: ModelRequest) -> bool:
        state = request.state if isinstance(request.state, Mapping) else {}
        stage = str(state.get("sp_current_stage") or "").strip().lower()
        current_action = state.get("sp_current_action")
        active_delegate = state.get("sp_active_delegate_id")
        loop_iteration = int(state.get("sp_loop_iteration") or 0)
        last_action = state.get("sp_last_action_id")
        # Perception/planning are the expensive first-decision boundary. Do
        # not impose this retry policy on later Central decisions after a child
        # result, where the normal LLM error middleware is sufficient.
        return stage in {"perception", "planning"} and current_action is None and not active_delegate and loop_iteration == 0 and not last_action

    @staticmethod
    def _is_central_decision_call(request: ModelRequest) -> bool:
        state = request.state if isinstance(request.state, Mapping) else {}
        stage = str(state.get("sp_current_stage") or "").strip().lower()
        return stage in {"perception", "planning", "research", "implementation", "verification", "reporting", "revision"} and state.get("sp_current_action") is None and not state.get("sp_active_delegate_id")

    def _run_key(self, request: ModelRequest) -> str:
        context = self._context(request)
        state = request.state if isinstance(request.state, Mapping) else {}
        return str(context.get("run_id") or state.get("sp_loop_run_id") or "anonymous")

    def _emit(self, payload: dict[str, Any]) -> None:
        try:
            from langgraph.config import get_stream_writer

            get_stream_writer()(payload)
        except Exception:
            logger.debug("Failed to emit Central resilience event", exc_info=True)

    def _retry_request(self, request: ModelRequest, *, expand_tokens: bool = False, error: BaseException | None = None) -> ModelRequest:
        settings = dict(getattr(request, "model_settings", {}) or {})
        current_max_tokens = settings.get("max_tokens")
        if isinstance(current_max_tokens, int) and current_max_tokens > 0:
            settings["max_tokens"] = max(current_max_tokens, self.retry_max_tokens) if expand_tokens else min(current_max_tokens, self.retry_max_tokens)
        else:
            settings["max_tokens"] = self.retry_max_tokens
        updates: dict[str, Any] = {"model_settings": settings}
        if isinstance(error, SPCentralInvalidToolCall):
            # The failed response is not in request.messages. A blind resend
            # therefore gives the model no indication that its protocol was
            # rejected. Supply only public tool names, never raw arguments or
            # provider reasoning. The existing retry limit remains unchanged.
            feedback = HumanMessage(
                content=(
                    "[HOST CENTRAL TOOL ARGUMENT REPAIR]\n"
                    + json.dumps({"failed_tool_names": sorted(error.tool_names)})
                    + "\nYour previous Central response was rejected because its tool call could not be parsed. "
                    "Regenerate the intended action from the existing task context using the native function-call API. "
                    "Arguments must be one valid JSON object matching the declared tool schema. "
                    "Do not return raw tool-call markup or guess missing argument values. "
                    "All existing workflow prerequisites and validation still apply."
                ),
                additional_kwargs={"hide_from_ui": True},
            )
            updates["messages"] = [*request.messages, feedback]
        return request.override(**updates)

    def _mark_fallback_used(self, run_key: str, phase: str) -> bool:
        key = (run_key, phase)
        with self._lock:
            if key in self._fallback_runs:
                return False
            self._fallback_runs.add(key)
            if len(self._fallback_runs) > 4096:
                self._fallback_runs = set(list(self._fallback_runs)[-2048:])
            return True

    def _fallback_response(self, request: ModelRequest, *, run_key: str) -> ModelResponse:
        call_id = f"sp-timeout-{uuid.uuid4().hex[:12]}"
        stage = str((request.state or {}).get("sp_current_stage") or "perception")
        self._emit(
            {
                "type": "sp_central_timeout_fallback",
                "run_id": run_key,
                "stage": stage,
                "message": "Central model request timed out twice; issuing one bounded THINK checkpoint.",
            }
        )
        return ModelResponse(
            result=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "sp_think",
                            "args": {
                                "task": "The Central model request stalled. Reassess the current task and choose the next SP action using the available context.",
                                "reason": "Bounded Central request recovery after two model timeouts.",
                                "stage": stage,
                            },
                            "id": call_id,
                            "type": "tool_call",
                        }
                    ],
                    additional_kwargs={"sp_central_timeout_recovery": True},
                )
            ]
        )

    @staticmethod
    def _result_failure(result: ModelCallResult) -> RuntimeError | None:
        """Reject silent model completions before the agent loop can terminate.

        Central may use free-form text as an implicit THINK action, but raw
        SP tool markup returned after a provider parser failure is not one.
        Native tool calls are valid. An
        empty message with no calls, however, cannot advance the SP protocol
        and would otherwise look like a successful terminal answer.
        """
        messages = getattr(result, "result", None)
        if isinstance(result, AIMessage):
            messages = [result]
        if not isinstance(messages, list) or not messages:
            return SPCentralEmptyResponse("CentralAgent returned no model messages")
        saw_length_limit = False
        for message in messages:
            if not isinstance(message, AIMessage):
                continue
            if message.tool_calls:
                return None
            invalid_sp_calls = [call for call in (message.invalid_tool_calls or []) if str(call.get("name") or "").startswith("sp_")]
            if invalid_sp_calls:
                tool_names = {str(call.get("name")) for call in invalid_sp_calls}
                names = ", ".join(sorted(tool_names))
                return SPCentralInvalidToolCall(f"CentralAgent emitted invalid or truncated SP tool arguments: {names}", tool_names=tool_names)
            saw_length_limit = saw_length_limit or str(message.response_metadata.get("finish_reason") or "") == "length"
            content = message.content
            unparsed_names = _unparsed_sp_tool_names(content)
            if unparsed_names:
                return SPCentralInvalidToolCall(
                    "CentralAgent returned unparsed SP tool markup: " + ", ".join(sorted(unparsed_names)),
                    requires_more_tokens=str(message.response_metadata.get("finish_reason") or "") in {"length", "max_tokens"},
                    tool_names=unparsed_names,
                )
            if isinstance(content, str) and content.strip():
                return None
            if isinstance(content, list) and any(str(item).strip() for item in content):
                return None
        return SPCentralEmptyResponse(
            "CentralAgent returned empty content with no SP action",
            requires_more_tokens=saw_length_limit,
        )

    async def _invoke_checked(
        self,
        handler: Callable[[ModelRequest], Awaitable[ModelCallResult]],
        request: ModelRequest,
        *,
        timeout_seconds: float,
    ) -> ModelCallResult:
        result = await asyncio.wait_for(handler(request), timeout=timeout_seconds)
        failure = self._result_failure(result)
        if failure is not None:
            raise failure
        return result

    def _emit_attempt_failure(
        self,
        request: ModelRequest,
        *,
        run_key: str,
        phase: str,
        attempt: int,
        timeout_seconds: float,
        error: BaseException,
    ) -> None:
        is_invalid_tool = isinstance(error, SPCentralInvalidToolCall)
        is_empty = isinstance(error, SPCentralEmptyResponse)
        self._emit(
            {
                "type": ("sp_central_invalid_tool_call" if is_invalid_tool else "sp_central_empty_response" if is_empty else "sp_central_model_timeout"),
                "run_id": run_key,
                "attempt": attempt,
                "timeout_seconds": timeout_seconds,
                "phase": phase,
                "stage": str((request.state or {}).get("sp_current_stage") or ""),
                "reason": str(error),
            }
        )

    @override
    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelCallResult]],
    ) -> ModelCallResult:
        if not self._is_central_decision_call(request):
            return await handler(request)

        run_key = self._run_key(request)
        initial = self._is_initial_central_call(request)
        phase = "initial" if initial else "post_delegate"
        first_timeout = self.initial_timeout_seconds if initial else self.retry_timeout_seconds
        try:
            return await self._invoke_checked(
                handler,
                request,
                timeout_seconds=first_timeout,
            )
        except (TimeoutError, SPCentralEmptyResponse, SPCentralInvalidToolCall) as first_exc:
            self._emit_attempt_failure(
                request,
                run_key=run_key,
                phase=phase,
                attempt=1,
                timeout_seconds=first_timeout,
                error=first_exc,
            )
            try:
                return await self._invoke_checked(
                    handler,
                    self._retry_request(
                        request,
                        expand_tokens=bool(getattr(first_exc, "requires_more_tokens", False)),
                        error=first_exc,
                    ),
                    timeout_seconds=self.retry_timeout_seconds,
                )
            except (TimeoutError, SPCentralEmptyResponse, SPCentralInvalidToolCall) as second_exc:
                self._emit_attempt_failure(
                    request,
                    run_key=run_key,
                    phase=phase,
                    attempt=2,
                    timeout_seconds=self.retry_timeout_seconds,
                    error=second_exc,
                )
                if self._mark_fallback_used(run_key, phase):
                    return self._fallback_response(request, run_key=run_key)
                if isinstance(second_exc, (SPCentralEmptyResponse, SPCentralInvalidToolCall)):
                    raise SPCentralEmptyResponse("CentralAgent returned an unusable response after retry") from second_exc
                raise SPCentralModelTimeout(f"CentralAgent model stalled after retry: {self.initial_timeout_seconds}s + {self.retry_timeout_seconds}s") from second_exc
            except Exception:
                raise
        except Exception:
            raise

    @override
    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelCallResult],
    ) -> ModelCallResult:
        # LangGraph's SP production path is async. Keep sync callers fully
        # compatible; a sync request cannot be safely interrupted without
        # killing its worker thread, so the existing error middleware handles
        # sync provider failures.
        return handler(request)
