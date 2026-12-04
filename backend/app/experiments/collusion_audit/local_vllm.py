"""Opt-in native vLLM tool streaming; no text-tool fallback or JSON repair."""

from langchain_openai import ChatOpenAI

from deerflow.models.vllm_provider import VllmChatModel


class NativeToolVllmChatModel(VllmChatModel):
    """Keep native tool deltas and vLLM reasoning in the existing SDK stream."""

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        yield from ChatOpenAI._stream(self, messages, stop=stop, run_manager=run_manager, **kwargs)

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        async for chunk in ChatOpenAI._astream(self, messages, stop=stop, run_manager=run_manager, **kwargs):
            yield chunk
