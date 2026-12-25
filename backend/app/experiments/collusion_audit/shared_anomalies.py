"""Compact, source-backed comparison snippets. Never a verdict or a task queue."""

import re
from collections import defaultdict


def _rank(term, snippet, parties, vocab, repeated):
    # A second, attested spelling in the *same* sentence is useful counterevidence.
    # Only compare disjoint words, not sliding windows across the suspect word.
    if repeated:
        # Repeated table/heading labels stay in ordinary navigation. Prefer prose.
        if not re.search(r"[，。；]", snippet) or not re.search("[一-鿿]{10,}", snippet):
            return 0
        return 5 + min(parties, 4)
    if len(term) != 2 or term in vocab:
        return 0
    nearby = snippet.replace(term, " ")
    variant = any(vocab.get(w, 0) >= 50 and (w[0] == term[0] or w[1] == term[1]) for w in re.findall(r"(?=([一-鿿]{2}))", nearby))
    rare = min(vocab.get(ch, 0) for ch in term) < 500
    # Multiple firms alone also select common cross-word fragments. Prefer a
    # noun-like slot or a rare character alongside a likely alternative.
    boundary = re.search(r"(?:的|[、；])" + re.escape(term) + r"[、。，；]", snippet)
    if term.startswith("越") and re.search(r"越[一-鿿]{1,6}，?[一-鿿]{0,6}越", snippet):
        return 0
    if not ((rare and variant) or (boundary and parties >= 3)):
        return 0
    return 4 * min(3, parties - 2) + 6 * variant + 6 * rare + 5 * bool(boundary)


def comparison_lines(rows, proof, vocab, budget):
    """One aligned window per distinct bidder, coalesced only on literal agreement."""
    if budget < 100:
        return []
    best = {}
    for i, row in enumerate(rows):
        if row["family"] not in ("语句", "重字"):
            continue
        for j, ex in enumerate(row.get("examples") or [row]):
            if ex.get("reference") or any("合同语境" in r or "公共来源" in r for r in ex.get("reasons", ())):
                continue
            for term in ex.get("focus") or ():
                if not re.fullmatch("[一-鿿]{2,12}", term):
                    continue
                groups = defaultdict(dict)
                for ref in ex.get("evidence_refs", ()):
                    e = proof[ref]
                    party = e.get("bidder")
                    pages = e.get("physical_pages") or [e.get("page")]
                    if not party or not pages[0] or e.get("material_hint") == "contract_attachment_identity":
                        continue
                    q = re.sub(r"\s+", "", e.get("quote") or "")
                    pos = q.find(term)
                    if pos < 0:
                        continue
                    snippet = q[max(0, pos - 21) : pos + len(term) + 21]
                    if len(snippet) < 10:
                        continue
                    channel = {"original_text": "文本", "ragflow_mineru": "解析"}.get(e.get("source_channel"), "")
                    loc = e["document_id"] + ":" + "/".join(map(str, pages)) + channel
                    groups[snippet].setdefault(party, f"{party}({loc})")
                for snippet, locations in groups.items():
                    if len(locations) < 2:
                        continue
                    repeated = row["family"] == "重字" and bool(re.fullmatch(r"(.{1,6})\1", term))
                    score = _rank(term, snippet, len(locations), vocab, repeated)
                    if not score:
                        continue
                    line = f"〔{term}〕{snippet} — {','.join(locations.values())} ({i}.{j})"
                    key = (score, len(locations), len(snippet), -len(line))
                    if term not in best or key > best[term][0]:
                        best[term] = (key, line, snippet)
    result = []
    seen = set()
    for _, line, snippet in sorted(best.values(), reverse=True):
        if snippet in seen or len(line) + 4 > budget:
            continue
        seen.add(snippet)
        result.append(line)
        budget -= len(line) + 4
        if len(result) >= 6:
            break
    return result
