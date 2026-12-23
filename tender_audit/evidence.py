"""Lossless evidence sharing inside one model request; never rewrite graph state."""

import copy
import hashlib
import json
import threading
from pathlib import Path

from langchain_core.messages import ToolMessage

REQUEST_PROJECTION_POLICY = "same_request_lossless_sources_v2"
REFERENCE_HELP = (
    "本请求各检索结果的chunks是来源索引字符串，或{ref,set,drop}。全文见当前这条结果的audit_shared_sources；"
    "公共文档字段见audit_shared_source_metadata。还原命中：合并公共字段与对应来源，再删除drop字段并覆盖set字段（省略即为空）。"
    "所有原文、真实id、位置和表格信息均完整保留；最终证据使用来源真实id，不使用s开头的内部索引。无需额外读取。"
)


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def project_sources(messages, *, dataset_id: str):
    """Share identical full sources, retaining per-occurrence metadata deltas.

    Unsupported/malformed search results leave the complete request unchanged.
    Other message types and tool-call/result order are never modified.
    """
    before = len(_dump([message.model_dump() for message in messages]))
    stats = {
        "policy": REQUEST_PROJECTION_POLICY,
        "before_chars": before,
        "after_chars": before,
        "source_occurrences": 0,
        "unique_sources": 0,
        "applied": False,
    }
    results = []
    for index, message in enumerate(messages):
        if not isinstance(message, ToolMessage) or message.name != "local_search_tool":
            continue
        try:
            value = json.loads(message.content)
        except (ValueError, TypeError):
            return messages, stats
        # Budget notices are tool results without chunks. Keep them verbatim
        # without disabling lossless sharing of all earlier retrievals.
        if (
            isinstance(value, dict)
            and "chunks" not in value
            and value.get("status")
            in (
                "gap_followup_used",
                "retrieval_budget_exhausted",
                "retrieval_failed",
                "missing_gap",
                "invalid_query",
            )
        ):
            continue
        if (
            not isinstance(value, dict)
            or "audit_shared_sources" in value
            or value.get("dataset_id") != dataset_id
            or not isinstance(value.get("chunks"), list)
        ):
            return messages, stats
        if any(
            not isinstance(c, dict)
            or not isinstance(c.get("content"), str)
            or not c.get("id")
            for c in value["chunks"]
        ):
            return messages, stats
        results.append((index, message, value))
    if not results:
        return messages, stats
    sources, identities = {}, {}
    projected = list(messages)
    for index, message, value in results:
        references = []
        for chunk in value["chunks"]:
            identity = (
                str(chunk["id"]),
                str(chunk.get("document_id") or chunk.get("doc_id") or ""),
                hashlib.sha256(chunk["content"].encode()).hexdigest(),
            )
            if identity not in identities:
                identities[identity] = f"s{len(sources) + 1:04d}"
                sources[identities[identity]] = chunk
            ref = identities[identity]
            canonical = sources[ref]
            overrides = {
                k: v
                for k, v in chunk.items()
                if k not in canonical or _dump(canonical[k]) != _dump(v)
            }
            removed = [k for k in canonical if k not in chunk]
            hit = {"ref": ref}
            if overrides:
                hit["set"] = overrides
            if removed:
                hit["drop"] = removed
            references.append(hit if overrides or removed else ref)
        projected[index] = message.model_copy(
            update={"content": _dump({**value, "chunks": references})}
        )
        stats["source_occurrences"] += len(references)
    last = results[-1][0]
    last_value = json.loads(projected[last].content)
    first = next(iter(sources.values()), {})
    common = {
        key: first[key]
        for key in ("dataset_id", "document_id", "document_keyword", "doc_id")
        if key in first
        and all(
            key in c and _dump(c[key]) == _dump(first[key]) for c in sources.values()
        )
    }
    factored = {
        ref: {key: value for key, value in chunk.items() if key not in common}
        for ref, chunk in sources.items()
    }
    projected[last] = projected[last].model_copy(
        update={
            "content": _dump(
                {
                    **last_value,
                    "audit_shared_source_metadata": common,
                    "audit_shared_sources": factored,
                    "audit_source_reference_instructions": REFERENCE_HELP,
                }
            )
        }
    )
    stats["unique_sources"] = len(sources)
    after = len(_dump([message.model_dump() for message in projected]))
    if after >= before:
        return messages, stats
    stats.update(after_chars=after, applied=True)
    return projected, stats


class EvidenceLedger:
    """Case-local immutable bodies plus exact per-hit provenance, no selection."""

    def __init__(self, dataset_id: str, directory: Path):
        self.dataset_id = dataset_id
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._sources = {}
        self.lock = threading.RLock()

    def add(self, chunks: list[dict], *, query: str) -> dict:
        with self.lock:
            new = 0
            for chunk in chunks:
                if not chunk.get("id") or not isinstance(chunk.get("content"), str):
                    raise ValueError(
                        "Canonical evidence requires source ID and complete body"
                    )
                key = (
                    self.dataset_id,
                    str(chunk.get("document_id") or chunk.get("doc_id") or ""),
                    str(chunk["id"]),
                    hashlib.sha256(chunk["content"].encode()).hexdigest(),
                )
                if key not in self._sources:
                    new += 1
                    self._sources[key] = {
                        "key": list(key),
                        "chunk": copy.deepcopy(chunk),
                        "hits": [],
                    }
                self._sources[key]["hits"].append(
                    {
                        "query": query,
                        "chunk": {
                            k: copy.deepcopy(v)
                            for k, v in chunk.items()
                            if k not in {"content", "content_with_weight"}
                        },
                    }
                )
            self._persist()
            return {
                "new_sources": new,
                "raw_hits": len(chunks),
                "unique_sources": len(self._sources),
            }

    def snapshot(self) -> list[dict]:
        with self.lock:
            return copy.deepcopy(list(self._sources.values()))

    def packet(self, references="", limit=96_000, *, require_references=False):
        """Prioritize cited sources; keep original body bytes and a local read manifest."""
        with self.lock:
            sources = list(self._sources.values())

            def priority(row):
                pos = references.find(str(row["chunk"]["id"]))
                return (pos < 0, max(0, pos))

            sources.sort(key=priority)
            blocks, omitted, manifest = [], [], []
            size = 0
            for row in sources:
                chunk = row["chunk"]
                cid = str(chunk["id"])
                heading = _dump(
                    {
                        "id": cid,
                        "document": chunk.get("document_keyword", ""),
                        "position": chunk.get("positions", []),
                    }
                )
                block = heading + "\n" + chunk["content"]
                cost = len(block) + bool(blocks)
                included = size + cost <= limit
                name = hashlib.sha256(_dump(row["key"]).encode()).hexdigest() + ".txt"
                file = self.directory / "audit-sources" / name
                file.parent.mkdir(exist_ok=True)
                if not file.exists():
                    file.write_bytes(chunk["content"].encode())
                manifest.append(
                    {
                        "id": cid,
                        "key": row["key"],
                        "included": included,
                        "path": "/mnt/user-data/outputs/audit-sources/" + name,
                    }
                )
                if included:
                    blocks.append(block)
                    size += cost
                elif require_references and cid in references:
                    raise ValueError(
                        "Required cited evidence exceeds inline character budget: "
                        + cid
                    )
                else:
                    omitted.append(cid)
            return "\n".join(blocks), omitted, manifest

    def read_source(self, chunk_id):
        with self.lock:
            return [
                r["chunk"]
                for r in self._sources.values()
                if str(r["chunk"]["id"]) == chunk_id
            ]

    def full_sources(self) -> list[dict]:
        # Keep the full body once per version, without repeating it in hits.
        return [
            {
                "key": row["key"],
                "chunk": row["chunk"],
                "hits": [
                    {
                        "query": h["query"],
                        "metadata": {
                            k: v
                            for k, v in h["chunk"].items()
                            if k not in {"content", "content_with_weight"}
                        },
                    }
                    for h in row["hits"]
                ],
            }
            for row in self.snapshot()
        ]

    def _persist(self):
        destination = self.directory / "evidence-ledger.json"
        temporary = destination.with_suffix(".tmp")
        value = {
            "version": 1,
            "dataset_id": self.dataset_id,
            "sources": self.snapshot(),
        }
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2))
        temporary.replace(destination)
