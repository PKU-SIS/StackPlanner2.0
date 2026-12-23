"""Opt-in native vLLM tool streaming; no text-tool fallback or JSON repair."""

from langchain_openai import ChatOpenAI

from deerflow.models.vllm_provider import VllmChatModel

from .request_budget import CURRENT_BUDGET, CURRENT_PAYLOAD, observe_error


class NativeToolVllmChatModel(VllmChatModel):
    """Keep native tool deltas and vLLM reasoning in the existing SDK stream."""

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        budget = CURRENT_BUDGET.get()
        if budget:
            CURRENT_PAYLOAD.set(budget.check(payload))
        return payload

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        CURRENT_PAYLOAD.set(None)
        try:
            yield from ChatOpenAI._stream(self, messages, stop=stop, run_manager=run_manager, **kwargs)
        except Exception as exc:
            observe_error(exc)
            raise

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        CURRENT_PAYLOAD.set(None)
        try:
            async for chunk in ChatOpenAI._astream(self, messages, stop=stop, run_manager=run_manager, **kwargs):
                yield chunk
        except Exception as exc:
            observe_error(exc)
            raise
