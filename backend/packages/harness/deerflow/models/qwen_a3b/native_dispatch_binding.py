"""Expose existing native dispatch rejections to Qwen's request schema only."""
import json


def install(model_class):
    from langchain_core.messages import AIMessage, HumanMessage
    from deerflow.sp.agent_tools import _action_payload
    from deerflow.sp.report.context import SPReportContextMiddleware, _request_state
    from deerflow.sp.report.hooks import report_context, report_delegate_dispatch_error

    original = SPReportContextMiddleware._augment_request
    if getattr(original, '_qwen_native_gate_binding', False):
        return

    def augment(self, request):
        result = original(self, request)
        if not isinstance(request.model, model_class):
            return result
        state = _request_state(request)
        if not report_context(state).is_active:
            return result
        runtime_context = getattr(getattr(request, 'runtime', None), 'context', None) or {}
        blocked = {}
        # These are eligibility probes only: no action is dispatched or persisted.
        # Supply the ordinary Outline lifecycle metadata so only the existing
        # native scheduling prerequisite determines availability.
        for role in ('outline',):
            identity = 'qwen-native-eligibility-' + role
            args = {'target_agent': role, 'task': 'Check native dispatch eligibility',
                    'metadata': {'report_action': 'resume', 'report_task': 'plan'}}
            payload = _action_payload('sp_delegate', args, tool_call_id=identity)
            candidate = {**state, 'messages': [*(state.get('messages') or []),
                AIMessage(content='', tool_calls=[{'name': 'sp_delegate', 'args': args, 'id': identity}])]}
            error = report_delegate_dispatch_error(candidate, identity, payload=payload,
                payload_builder=lambda values, call_id: _action_payload('sp_delegate', values, tool_call_id=call_id),
                run_id=runtime_context.get('run_id'))
            if error:
                blocked[role] = error
        messages = [m for m in result.messages if getattr(m, 'name', None) != 'qwen_native_dispatch_constraints']
        messages.append(HumanMessage(name='qwen_native_dispatch_constraints', content=json.dumps(
            {'blocked_delegate_roles': blocked, 'basis': 'unchanged native report_delegate_dispatch_error'},
            ensure_ascii=False)))
        return result.override(messages=messages)

    augment._qwen_native_gate_binding = True
    SPReportContextMiddleware._augment_request = augment
