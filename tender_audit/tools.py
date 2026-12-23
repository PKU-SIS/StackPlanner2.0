"""Bound RAGFlow with exact-query cache, atomic limits and full raw responses."""

import asyncio
import copy
import json

from langchain_core.tools import StructuredTool

from tender_audit.ragflow import RagClient
from tender_audit.control import RETRIEVAL_GENERATION, READ_SCOPE


class RagTool(RagClient):
    def __init__(self, *args, control, ledger, **kwargs):
        super().__init__(*args, **kwargs)
        if ledger.dataset_id != self.dataset:
            raise ValueError("Evidence ledger must match bound dataset")
        self.control, self.ledger = control, ledger
        self.cache, self.inflight = {}, {}
        self.gap_denials = 0
        self.semaphore = asyncio.Semaphore(4)
        self.cache_hits = self.http_attempts = self.budget_denials = (
            self.tool_requests
        ) = 0

    async def search(self, query, *, gap=None, generation=None):
        self.tool_requests += 1
        query = query.strip()
        if gap is not None:
            gap = gap.strip()
            if not gap:
                return {"status": "missing_gap", "message": "填写需要补齐的缺口名称。"}
        if not query:
            return {"status": "invalid_query", "message": "Query cannot be empty"}
        # Strip outer whitespace only; do not guess semantic equivalence.
        key = (self.dataset, query)
        if key in self.cache or key in self.inflight:
            self.cache_hits += 1
            self.control.record_reuse(generation or RETRIEVAL_GENERATION.get())
            self.trace.event("audit.cache_hit", query=query, dataset_id=self.dataset)
            value = self.cache.get(key)
            if value is None:
                value = await asyncio.shield(self.inflight[key])
            return copy.deepcopy(value)
        generation = generation or RETRIEVAL_GENERATION.get()
        if generation is None:
            raise RuntimeError(
                "Retrieval must run within a tracked Researcher generation"
            )
        denied = self.control.reserve(generation, gap)
        if denied:
            if denied["status"] == "gap_followup_used":
                self.gap_denials += 1
                self.trace.event(
                    "audit.gap_reused", query=query, generation=generation, **denied
                )
                return denied
            self.budget_denials += 1
            self.trace.event("audit.budget_denied", query=query, **denied)
            return denied
        future = asyncio.get_running_loop().create_future()
        self.inflight[key] = future
        novelty = {}
        source_ids = []
        try:
            async with self.semaphore:
                self.trace.event(
                    "audit.gap_search", gap=gap, query=query, generation=generation
                )
                self.http_attempts += 1
                try:
                    value = await super().search(query)
                except Exception as exc:
                    value = {
                        "status": "retrieval_failed",
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    }
            self.control.record_search(query, "chunks" in value)
            if "chunks" in value:
                source_ids = [str(c["id"]) for c in value["chunks"]]
                novelty = self.ledger.add(value["chunks"], query=query)
                self.cache[key] = copy.deepcopy(value)
            future.set_result(value)
            return value
        except BaseException:
            future.cancel()
            raise
        finally:
            self.inflight.pop(key, None)
            self.control.complete(generation, novelty, gap=gap, source_ids=source_ids)

    def metrics(self):
        return {
            "tool_requests": self.tool_requests,
            "gap_denials": self.gap_denials,
            "http_attempts": 0
            if self.url.startswith("https://snapshot.invalid/")
            else self.http_attempts,
            "cache_hits": self.cache_hits,
            "budget_denials": self.budget_denials,
            "query_batches": sum(
                bool(r["calls"]) for r in self.control.generations.values()
            ),
            "unique_sources": len(self.ledger.snapshot()),
        }


def configure(trace, rag):
    global local_search_tool, read_evidence, read_file, write_file, str_replace

    async def search(query: str, gap: str) -> str:
        """Search the bound tender. gap is a short, stable name for a missing fact under the rule. Reuse the same gap name for alternative queries and later checks of that fact. Batch independent searches together. The gap label is local; only query is sent to RAGFlow."""
        return json.dumps(await rag.search(query, gap=gap), ensure_ascii=False)

    local_search_tool = StructuredTool.from_function(
        coroutine=search,
        name="local_search_tool",
        description=search.__doc__,
        callbacks=[trace],
    )

    async def read(chunk_id: str) -> str:
        """Read an omitted ID from this delegation's evidence packet once. Use the original chunk ID, never a shared index."""
        scope = READ_SCOPE.get()
        if scope is not None:
            denied = scope.claim(chunk_id, RETRIEVAL_GENERATION.get())
            if denied:
                trace.event(
                    "audit.ledger_read_denied", chunk_id=chunk_id, reason=denied
                )
                return json.dumps(
                    {
                        "status": denied,
                        "message": "仅可回读未内联清单中的真实 ID 一次。使用已有原文交接，找不到的来源不得据此推定已核实。",
                    },
                    ensure_ascii=False,
                )
        rows = rag.ledger.read_source(chunk_id)
        trace.event("audit.ledger_read", chunk_id=chunk_id, versions=len(rows))
        return json.dumps(
            [
                {
                    "id": c["id"],
                    "position": c.get("positions", []),
                    "content": c["content"],
                }
                for c in rows
            ],
            ensure_ascii=False,
        )

    read_evidence = StructuredTool.from_function(
        coroutine=read,
        name="read_evidence",
        description=read.__doc__,
        callbacks=[trace],
    )
    from deerflow.sandbox import tools as native

    for name in ("read_file", "write_file", "str_replace"):
        globals()[name] = getattr(native, name + "_tool").model_copy(
            update={"callbacks": [trace]}
        )
