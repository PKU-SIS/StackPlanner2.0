"""Corpus spelling hypotheses and text-channel counterevidence, never verdicts."""

import copy
import math
import re
from collections import Counter, defaultdict
from functools import lru_cache

CN = re.compile(r"[\u4e00-\u9fff]{2,}")


def compact(text):
    return re.sub(r"\s+", "", text)


def plain(text):
    return re.sub(r"[\W_]+", "", text)


def pages(row):
    return row.get("physical_pages") or ([row["page"]] if isinstance(row.get("page"), int) else [])


def unknown_sequences(text, vocab, stats=None):
    text = compact(text)
    total, longest = stats or (math.log(max(1, sum(vocab.values()))), min(16, max(map(len, vocab), default=1)))
    route = {len(text): (0, len(text))}
    for i in range(len(text) - 1, -1, -1):
        ends = [j for j in range(i + 1, min(len(text), i + longest) + 1) if vocab.get(text[i:j])]
        route[i] = max((math.log(vocab.get(text[i:j]) or 1) - total + route[j][0], j) for j in ends or [i + 1])
    words = []
    i = 0
    while i < len(text):
        j = route[i][1]
        words.append(text[i:j])
        i = j
    result = {word for word in words if 2 <= len(word) <= 4 and not vocab.get(word)}
    for i in range(len(words)):
        value = ""
        for word in words[i : i + 4]:
            if len(word) != 1 or not re.fullmatch(r"[\u4e00-\u9fff]", word):
                break
            value += word
            if 2 <= len(value) <= 4 and not vocab.get(value):
                result.add(value)
    return result


def lexical_hypotheses(rows, by_doc, vocab):
    counts = {}
    index = defaultdict(set)
    page_index = defaultdict(lambda: defaultdict(list))
    for doc, blocks in by_doc.items():
        counts[doc] = {n: Counter() for n in (2, 3, 4)}
        for block in blocks:
            text = compact(block.get("text", ""))
            for match in CN.finditer(text):
                value = match[0]
                for n in counts[doc]:
                    counts[doc][n].update(value[i : i + n] for i in range(len(value) - n + 1))
            for page in pages(block):
                page_index[doc][page].append((block, plain(text)))
        for word in counts[doc][2]:
            if vocab.get(word):
                index[(0, word[0])].add(word)
                index[(1, word[1])].add(word)

    stats = math.log(max(1, sum(vocab.values()))), min(16, max(map(len, vocab), default=1))

    @lru_cache(maxsize=8192)
    def unknown(text):
        return unknown_sequences(text, vocab, stats)

    def counterevidence(row, word, alt):
        found = []
        for evidence in row.get("evidence", []):
            doc = evidence.get("document_id")
            text = plain(row.get("text_a") if doc == row.get("document_a") else row.get("text_b", ""))
            at = text.find(word)
            if at < 0:
                continue
            before, after = text[max(0, at - 6) : at], text[at + len(word) : at + len(word) + 6]
            if len(before) < 3 or len(after) < 3:
                continue
            for page in pages(evidence):
                for other, value in page_index[doc][page]:
                    if not evidence.get("source_channel") or not other.get("source_channel") or other["source_channel"] == evidence["source_channel"]:
                        continue
                    for match in re.finditer(re.escape(alt), value):
                        if before[-4:] not in value[max(0, match.start() - 10) : match.start()] or after[:4] not in value[match.end() : match.end() + 10]:
                            continue
                        record = {
                            "document_id": doc,
                            "physical_pages": pages(other),
                            "source_channel": other["source_channel"],
                            "observed_channel": evidence["source_channel"],
                            "comparison_excerpt": value[max(0, match.start() - 65) : match.end() + 65],
                            "original_glyph_verdict": None,
                        }
                        if record not in found:
                            found.append(record)
        return found

    result = {}
    for offset, row in enumerate(rows):
        a, b = row.get("document_a"), row.get("document_b")
        if not a or not b or a == b or a not in counts or b not in counts:
            continue
        ta, tb = compact(row.get("text_a", "")), compact(row.get("text_b", ""))
        shared = unknown(ta) & unknown(tb)
        suggestions = set()
        for word in shared:
            if len(word) != 2:
                continue
            for alt in index[(0, word[0])] | index[(1, word[1])]:
                if alt != word:
                    suggestions.add((word, alt, "single_character_variant"))
        for n in (3, 4):
            aa = {v[i : i + n] for v in CN.findall(ta) for i in range(len(v) - n + 1)}
            bb = {v[i : i + n] for v in CN.findall(tb) for i in range(len(v) - n + 1)}
            for word in aa & bb:
                for i in range(n - 1):
                    alt = word[:i] + word[i + 1] + word[i] + word[i + 2 :]
                    if alt != word:
                        suggestions.add((word, alt, "adjacent_transposition"))
        for word, alt, mode in suggestions:
            n = len(word)
            observed = [counts[doc][n][word] for doc in (a, b)]
            alternative = [counts[doc][n][alt] for doc in (a, b)]
            if max(observed) > 12 or min(alternative) < 1:
                continue
            score = sum(alternative) / (1 + sum(observed))
            frequency_hypothesis = min(alternative) >= 5 and score >= (12 if mode == "single_character_variant" else 5)
            if not frequency_hypothesis and vocab.get(alt, 0) < 1000:
                continue
            disagreement = counterevidence(row, word, alt)
            if not frequency_hypothesis and not disagreement:
                continue
            key = (a, b, word, alt, ta, tb)
            if key in result:
                result[key]["shared_context_offsets"].append(offset)
                continue
            result[key] = {
                "kind": "source_text_channel_disagreement" if disagreement else "shared_lexical_variant_hypothesis",
                "variant_mode": mode,
                "document_a": a,
                "document_b": b,
                "round": row.get("round"),
                "lot": row.get("lot"),
                "observed_form": word,
                "comparison_form": alt,
                "observed_counts": observed,
                "comparison_counts": alternative,
                "corpus_ratio": score,
                "shared_context_offsets": [offset],
                "text_a": row["text_a"],
                "text_b": row["text_b"],
                "evidence": copy.deepcopy(row.get("evidence", [])),
                "text_channel_counterevidence": disagreement,
                "visual_confirmation_required": True,
                "risk_verdict": None,
                "review_note": "频率差或词典命中只是核验问题，不是错字或风险结论；不得据文字通道替代可见字形。核对语义、各端原图及公共来源；正常词语、行业用语或真实文本通道冲突均需分别说明。",
            }
    return sorted(result.values(), key=lambda item: (-item["corpus_ratio"], item["observed_form"], item["comparison_form"], item["document_a"], item["text_a"]))


@lru_cache(maxsize=1)
def public_vocabulary():
    from pathlib import Path

    source = Path(__file__).with_name("resources") / "jieba-0.42.1-dict.txt"
    result = {}
    for line in source.read_text(encoding="utf-8").splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[1].isdigit():
            result[fields[0]] = int(fields[1])
    return result


def source_locations(evidence):
    grouped = {}
    for item in evidence:
        key = (item.get("document_id"), item.get("bidder"), item.get("source_channel"))
        row = grouped.setdefault(key, {"document_id": key[0], "bidder": key[1], "source_channel": key[2], "physical_pages": set()})
        row["physical_pages"].update(pages(item))
    return [{**row, "physical_pages": sorted(row["physical_pages"]), "source_span_is_not_precise_word_location": True} for row in grouped.values()]


def lexical_focus(hypotheses, limit=40):
    groups = {}
    for offset, row in enumerate(hypotheses):
        key = (row["document_a"], row["document_b"], row["observed_form"])
        group = groups.setdefault(key, {"representative": row, "hypothesis_offsets": [], "comparison_forms": []})
        group["hypothesis_offsets"].append(offset)
        if row["comparison_form"] not in group["comparison_forms"]:
            group["comparison_forms"].append(row["comparison_form"])
    selected, primary = [], []
    for group in list(groups.values())[:limit]:
        row = group["representative"]
        primary.append({**copy.deepcopy(row), "additional_hypothesis_offsets": group["hypothesis_offsets"], "comparison_forms": group["comparison_forms"], "focus_is_not_full_collection": True})

        def excerpt(value):
            value = compact(value)
            at = value.find(row["observed_form"])
            return value[max(0, at - 90) : at + len(row["observed_form"]) + 110]

        selected.append(
            {
                "observed_form": row["observed_form"],
                "comparison_forms": group["comparison_forms"][:4],
                "additional_comparison_form_count": max(0, len(group["comparison_forms"]) - 4),
                "document_a": row["document_a"],
                "document_b": row["document_b"],
                "excerpt_a": excerpt(row["text_a"]),
                "excerpt_b": excerpt(row["text_b"]),
                "hypothesis_offsets": group["hypothesis_offsets"],
                "shared_context_offsets": row["shared_context_offsets"],
                "source_locations": source_locations(row["evidence"]),
                "text_channel_counterevidence": row["text_channel_counterevidence"],
                "visual_confirmation_required": True,
                "risk_verdict": None,
            }
        )
    return primary, {
        "total_hypotheses": len(hypotheses),
        "unique_observed_forms_by_pair": len(groups),
        "shown_forms": len(selected),
        "observations": selected,
        "full_collection": "shared_lexical_hypotheses",
        "not_an_error_or_risk_count": True,
        "note": "完整词频观测均持久化；此处为按实际比率分组的有限核验焦点。频率或词典不是错字结论，比较词也不是正确答案。先快速读语义，再对真正疑点核原图与公共来源；不为完成逐条台账反复通读全集。",
    }
