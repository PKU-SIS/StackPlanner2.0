"""Retrieve full chunks from one RAGFlow dataset and record raw responses."""

import json
import time
from pathlib import Path
from uuid import uuid4

import httpx


def visible_chunk(chunk):
    return {
        k: v
        for k, v in chunk.items()
        if k != "content_with_weight"
        and not k.endswith(("_ltks", "_tks"))
        and (k == "content" or v not in (None, "", [], {}))
    }


class RagClient:
    def __init__(self, url, key, dataset, trace, outputs, transport=None):
        self.url, self.key, self.dataset, self.trace, self.outputs, self.transport = (
            url,
            key,
            dataset,
            trace,
            Path(outputs),
            transport,
        )
        self.outputs.mkdir(parents=True, exist_ok=True)

    async def search(self, query):
        payload = {
            "question": query,
            "dataset_ids": [self.dataset],
            "page": 1,
            "page_size": 15,
            "similarity_threshold": 0.0,
            "vector_similarity_weight": 0.7,
            "top_k": 1024,
            "keyword": False,
            "highlight": False,
        }
        record = {
            "tool": "local_search_tool",
            "tool_call_id": uuid4().hex,
            "query": query,
            "url": self.url,
            "payload": payload,
        }
        start = time.monotonic()
        raw = None
        try:
            async with httpx.AsyncClient(
                timeout=240, trust_env=False, transport=self.transport
            ) as client:
                response = await client.post(
                    self.url,
                    json=payload,
                    headers={"Authorization": "Bearer " + self.key},
                )
                response.raise_for_status()
                raw = response.json()
            if raw.get("code") not in [None, 0]:
                raise RuntimeError(f"RAGFlow business error {raw.get('code')}")

            chunks = [
                visible_chunk(
                    {
                        **c,
                        "id": str(c.get("id") or c.get("chunk_id") or ""),
                        "content": c.get("content_with_weight")
                        or c.get("content")
                        or "",
                    }
                )
                for c in (raw.get("data") or {}).get("chunks", [])
            ]
            record.update(
                status="completed",
                http_status=response.status_code,
                chunk_count=len(chunks),
                chunk_ids=[c["id"] for c in chunks],
            )
            name = "retrieval-" + record["tool_call_id"] + ".json"
            result = {
                "dataset_id": self.dataset,
                "chunks": chunks,
                "chunk_count": len(chunks),
                "source_read_path": "/mnt/user-data/outputs/" + name,
            }
            (self.outputs / name).write_text(
                json.dumps(result, ensure_ascii=False, indent=2)
            )
            return result
        except Exception as exc:
            record.update(status="failed", error=str(exc))
            raise
        finally:
            record["duration_ms"] = (time.monotonic() - start) * 1000
            self.trace.record_tool(record, raw)
