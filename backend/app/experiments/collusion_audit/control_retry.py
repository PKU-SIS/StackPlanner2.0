"""Require a real control call for unattended HTML audits, without choosing an action."""

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage
from openai import BadRequestError


class AuditControlMiddleware(AgentMiddleware):
    def __init__(self, trace):
        self.trace = trace
        self.supports_required = True
        self.exhausted = False

    def _limit_idle_controls(self, request, names):
        """Read committed SP actions, never model text. Respect restricted recovery schemas."""
        state = getattr(request, "state", None) or {}
        run = state.get("sp_loop_run_id")
        if not run or "sp_delegate" not in names:
            return request, names
        recent = []
        ledger = state.get("sp_idempotency_ledger") or {}
        for action in sorted(ledger.values(), key=lambda a: a.get("loop_iteration") or 0, reverse=True):
            kind = action.get("action_type")
            if action.get("run_id") != run or kind not in {"THINK", "REPLAN", "SUMMARIZE"}:
                break
            recent.append(kind)
            if len(recent) >= 4:
                break
        if recent.count("REPLAN") < 2 and len(recent) < 4:
            return request, names
        blocked = {"sp_replan"}
        if len(recent) >= 3:
            blocked.update({"sp_think", "sp_summarize"})
        keep = [name for name in names if name not in blocked]
        if keep == names:
            return request, names
        tools = [tool for tool, name in zip(request.tools, names) if name in keep]
        hint = HumanMessage(name="audit_control_progress", content="近期仅有规划、思考或摘要，没有新增取证或交付。直接执行下一项实质动作。已有材料可用，不重复核查已解决事项；有具体证据缺口仍可补查。")
        self.trace.event("collusion.idle_controls_limited", recent=recent, removed=sorted(set(names) - set(keep)))
        return request.override(tools=tools, messages=[*request.messages, hint]), keep

    async def awrap_model_call(self, request, handler):
        self.exhausted = False
        names = [tool.get("function", tool).get("name", "") if isinstance(tool, dict) else getattr(tool, "name", "") for tool in request.tools]
        if not names or not all(isinstance(name, str) and name.startswith("sp_") for name in names) or request.tool_choice not in (None, "auto") or "tool_choice" in request.model_settings:
            return await handler(request)
        request, names = self._limit_idle_controls(request, names)
        for attempt in range(3):
            current = request
            if attempt:
                hint = HumanMessage(
                    content="上次只返回了文字，未执行任何动作。已有证据和文件仍在，勿重复已完成的工作。请根据当前状态自主选择可用控制工具并通过真实 tool_calls 调用，不要将指令写进正文。当前允许：" + "、".join(names),
                    name="audit_control_retry",
                )
                current = current.override(messages=[*request.messages, hint])
            if self.supports_required:
                try:
                    result = await handler(current.override(tool_choice="required"))
                except BadRequestError as exc:
                    detail = str(exc).lower()
                    if not ("tool_choice" in detail or "tool choice" in detail) or not any(s in detail for s in ("not support", "unsupported", "not allowed", "not implemented", "only supports", "not available")):
                        raise
                    self.supports_required = False
                    self.trace.event("collusion.required_unsupported", tools=names)
                    result = await handler(current)
            else:
                result = await handler(current)
            messages = [result] if isinstance(result, AIMessage) else getattr(result, "result", [])
            # Empty, malformed, truncated and provider-error replies retain native recovery.
            if len(messages) != 1 or not isinstance(messages[0], AIMessage):
                return result
            answer = messages[0]
            if answer.tool_calls or answer.invalid_tool_calls or not answer.text.strip() or answer.response_metadata.get("finish_reason") not in (None, "stop"):
                if attempt and answer.tool_calls:
                    self.trace.event("collusion.control_recovered", reminders=attempt)
                return result
            self.exhausted = attempt == 2
            self.trace.event("collusion.control_no_action", attempt=attempt + 1, exhausted=self.exhausted, tools=names)
        return result
