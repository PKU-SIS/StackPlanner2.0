"""Paired shared prose for language review; no error dictionary or verdict."""

import json
import re

from .m01_recall import canonical


def shared_sentence_contexts(members):
    result, index = [], {}
    for offset, member in enumerate(members):
        endpoints = member.get("evidence", [])
        if len(endpoints) < 2:
            continue
        a, b = endpoints[:2]
        raw_a, raw_b = a.get("quote", ""), b.get("quote", "")
        nb, mapping, _ = canonical(raw_b)
        for match in re.finditer(r"[^。！？；]+[。！？；]?", raw_a):
            quote_a = match[0].strip()
            na, _, _ = canonical(quote_a)
            if len(na) < 24:
                continue
            at = nb.find(na)
            if at < 0:
                continue
            lo, hi = mapping[at], mapping[at + len(na) - 1] + 1
            tail = re.match(r"[\s。！？；]*", raw_b[hi:])
            hi += len(tail[0])
            quote_b = raw_b[lo:hi].strip()
            key = (
                member.get("round"),
                member.get("lot"),
                member["document_a"],
                member["document_b"],
                na,
            )
            pair = []
            for source, quote, span in [
                (
                    a,
                    quote_a,
                    [
                        match.start() + len(match[0]) - len(match[0].lstrip()),
                        match.start()
                        + len(match[0])
                        - len(match[0].lstrip())
                        + len(quote_a),
                    ],
                ),
                (b, quote_b, [lo, hi]),
            ]:
                ev = {
                    k: v
                    for k, v in source.items()
                    if k
                    not in {
                        "quote",
                        "normalized_span",
                        "context_before",
                        "context_after",
                    }
                }
                ev.update(
                    quote=quote,
                    parent_normalized_span=source.get("normalized_span"),
                    parent_quote_character_span=span,
                    source_page_range_is_parent_member_range=True,
                )
                pair.append(ev)
            if key in index:
                row = result[index[key]]
                if offset not in row["member_offsets"]:
                    row["member_offsets"].append(offset)
                signatures = {
                    (
                        e["document_id"],
                        tuple(e.get("physical_pages", [])),
                        tuple(e.get("chunk_ids", [])),
                        e.get("source_channel"),
                        e["quote"],
                    )
                    for e in row["evidence"]
                }
                for e in pair:
                    sig = (
                        e["document_id"],
                        tuple(e.get("physical_pages", [])),
                        tuple(e.get("chunk_ids", [])),
                        e.get("source_channel"),
                        e["quote"],
                    )
                    if sig not in signatures:
                        row["evidence"].append(e)
                        signatures.add(sig)
                continue
            index[key] = len(result)
            result.append(
                {
                    "kind": "shared_sentence_for_semantic_review",
                    "document_a": member["document_a"],
                    "document_b": member["document_b"],
                    "round": member.get("round"),
                    "lot": member.get("lot"),
                    "text_a": quote_a,
                    "text_b": quote_b,
                    "shared_normalized_chars": len(na),
                    "member_offsets": [offset],
                    "error_verdict": None,
                    "source_origin_status": "not_verified",
                    "review_note": "Identical wording can preserve the same mistake or be entirely normal/public text. Review grammar, terminology, other wording in each file, public origins and original pages. No error or collusion verdict is computed; overlapping windows/duplicate channels are not independent risks. Parent source page ranges are retained without inventing a finer page.",
                    "evidence": pair,
                }
            )
    return result


def sentence_overview(rows, max_chars=60000):
    """Complete sentence pairs, with an explicit boundary for large collections."""
    entries, size, omitted = [], 0, []
    for offset, row in enumerate(rows):
        pages = {}
        for e in row.get("evidence", []):
            pages.setdefault(e["document_id"], set()).update(
                e.get("physical_pages", [])
            )
        item = {
            "offset": offset,
            "document_a": row["document_a"],
            "document_b": row["document_b"],
            "text_a": row["text_a"],
            "text_b": row["text_b"],
            "source_pages": {k: sorted(v) for k, v in pages.items()},
        }
        length = len(json.dumps(item, ensure_ascii=False))
        if size + length > max_chars:
            omitted.append(offset)
            continue
        entries.append(item)
        size += length
    return {
        "total": len(rows),
        "shown": len(entries),
        "complete_sentence_pairs": entries,
        "omitted_offsets": omitted,
        "complete_collection_in_message": not omitted,
        "note": "Sentence text is complete for every shown pair. This is source navigation, not semantic review or verified non-template attribution. Other rows remain in the full shared_semantic_review_contexts collection.",
    }
