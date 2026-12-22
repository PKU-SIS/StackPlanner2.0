"""Require a real control call for unattended HTML audits, without choosing an action."""

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage
from openai import BadRequestError


class AuditControlMiddleware(AgentMiddleware):
    def __init__(self, trace):
        self.trace = trace
        self.supports_required = True
        self.exhausted = False

    async def awrap_model_call(self, request, handler):
        self.exhausted = False
        names = [tool.get("function", tool).get("name", "") if isinstance(tool, dict) else getattr(tool, "name", "") for tool in request.tools]
        if not names or not all(isinstance(name, str) and name.startswith("sp_") for name in names) or request.tool_choice not in (None, "auto") or "tool_choice" in request.model_settings:
            return await handler(request)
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
