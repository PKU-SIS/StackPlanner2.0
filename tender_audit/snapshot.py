"""Optional deterministic lexical retrieval over an exported RAGFlow dataset."""

import json
import math
import re
from collections import Counter
import httpx


def terms(text):
    for run in re.findall(
        r"[a-z0-9]+(?:[.%-][a-z0-9]+)*|[\u3400-\u9fff]+",
        re.sub("<[^>]+>", " ", text).lower(),
    ):
        if run.isascii() or len(run) < 2:
            yield run
        else:
            for n in (2, 3):
                for i in range(len(run) - n + 1):
                    yield run[i : i + n]


class Snapshot:
    def __init__(self, path, dataset):
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        self.dataset = dataset
        if obj["dataset_id"] != dataset:
            raise ValueError("Snapshot dataset mismatch")
        self.chunks = [
            c for d in obj["documents"] for c in d["chunks"] if c.get("available", True)
        ]
        if not self.chunks or any(
            c["dataset_id"] != dataset or not c["id"] or not c["content"].strip()
            for c in self.chunks
        ):
            raise ValueError("Missing source or mixed dataset")
        self.tf = [Counter(terms(c["content"])) for c in self.chunks]
        n = len(self.chunks)
        lengths = [sum(t.values()) for t in self.tf]
        avg = max(1, sum(lengths) / n)
        self.norm = [1.2 * (0.25 + 0.75 * s / avg) for s in lengths]
        df = Counter(term for counts in self.tf for term in counts)
        self.idf = {k: math.log(1 + (n - f + 0.5) / (f + 0.5)) for k, f in df.items()}

    def search(self, query, size=15):
        keys = sorted(set(terms(query)) & self.idf.keys())

        def score(i):
            tf = self.tf[i]
            return sum(
                self.idf[k] * tf[k] * 2.2 / (tf[k] + self.norm[i])
                for k in keys
                if k in tf
            )

        ranked = sorted(
            ((score(i), i) for i in range(len(self.chunks))),
            key=lambda x: (-x[0], x[1]),
        )
        return [
            dict(self.chunks[i], snapshot_score=s) for s, i in ranked[:size] if s > 0
        ]

    def respond(self, request):
        payload = json.loads(request.content)
        if payload["dataset_ids"] != [self.dataset]:
            raise ValueError("Unbound dataset")
        return httpx.Response(
            200,
            json={
                "code": 0,
                "retriever": "snapshot_bm25",
                "data": {
                    "chunks": self.search(payload["question"], payload["page_size"])
                },
            },
        )


def compact_snapshot_messages(messages, dataset):
    """Only project the single-document snapshot. Raw positions stay on disk."""
    from langchain_core.messages import ToolMessage

    result = list(messages)
    for i, m in enumerate(messages):
        if not isinstance(m, ToolMessage) or m.name != "local_search_tool":
            continue
        try:
            data = json.loads(m.content)
            if (
                not isinstance(data, dict)
                or data.get("dataset_id") != dataset
                or not isinstance(data.get("chunks"), list)
            ):
                continue
            data["chunks"] = [
                {
                    "id": c["id"],
                    "content": c["content"],
                    "document_id": c["document_id"],
                    "pages": list(
                        dict.fromkeys(pos[0] for pos in c.get("positions", []) if pos)
                    ),
                }
                for c in data["chunks"]
            ]
        except (TypeError, ValueError, KeyError, IndexError):
            continue
        result[i] = m.model_copy(
            update={
                "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            }
        )
    return result
