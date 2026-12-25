"""A bounded review index. Each locator refers to a complete source-backed example."""

import re
from collections import Counter, defaultdict
from functools import lru_cache


def clean(s):
    return re.sub(r"\s+", "", s or "")


def clip(q, t, r):
    i = q.find(t)
    if i < 0:
        return q[: 2 * r]
    return q[max(0, i - r) : i + len(t) + r]


@lru_cache(maxsize=1)
def lexicon():
    from bid_audit.shared_lexical_quality import public_vocabulary

    vocab = public_vocabulary()
    # Only internal single-character corruption of an attested four-character term.
    forms = set()
    for t in vocab:
        if len(t) == 4:
            forms.add(t[0] + "?" + t[2:])
            forms.add(t[:2] + "?" + t[3])
    return vocab, forms


@lru_cache(maxsize=16384)
def noteworthy(q):
    vocab, forms = lexicon()
    hits = []
    for part in re.finditer(r"[一-鿿]{4,}", q):
        for i in range(len(part[0]) - 3):
            w = part[0][i : i + 4]
            if w in vocab:
                if re.search(r"(?:严禁|禁止|不得|防止|杜绝|必须).?$", part[0][:i]):
                    hits.append((82, clip(q, w, 6)))
                continue
            if w[0] + "?" + w[2:] in forms or w[:2] + "?" + w[3] in forms:
                if w[:2] not in vocab or w[2:] not in vocab:
                    hits.append((79, clip(q, w, 4)))
    return hits


def variants(quotes, ex):
    # Use the actual edit's adjacent characters, including when the same term occurs repeatedly.
    if len(quotes) < 2 or not ex.get("differences"):
        return
    vocab, _ = lexicon()
    for e in ex["differences"]:
        a, b = e["before"], e["after"]
        if not (len(a) == len(b) and 1 <= len(a) <= 4 and re.fullmatch("[一-鿿]+", a + b)):
            continue
        for left, right in [(a, b), (b, a)]:
            q = next((q for q in quotes if left in q), "")
            for m in re.finditer(left, q):
                off = m.start()
                for i, j in [(0, 1), (1, 0), (0, 2), (2, 0)]:
                    if off < i or m.end() + j > len(q):
                        continue
                    prefix_text = q[off - i : off]
                    r = q[m.end() : m.end() + j]
                    src = prefix_text + left + r
                    dst = prefix_text + right + r
                    if src not in vocab and vocab.get(dst, 0) > 8 and any(dst in text for text in quotes):
                        yield (
                            83,
                            clip(q, src, 5) + "↔" + clip(next(text for text in quotes if dst in text), dst, 5),
                        )


def excerpts(row, ex, ev):
    family = row["family"]
    quotes = list(dict.fromkeys(clean(e.get("quote")) for e in ev if e.get("quote")))
    if not quotes:
        return
    x = quotes[0]
    targets = ex.get("focus", [])
    # Detect a useful reading window even when only one endpoint contains the typo.
    if family in (
        "语句",
        "合同语句",
        "专项共句",
        "长段",
        "局部异文",
        "成组替换",
        "局部改写",
    ):
        yield from noteworthy(x)
        yield from variants(quotes, ex)
        # Named deliverables, numbered items, substituted work products and process terms.
        for q in quotes[:2]:
            for m in re.finditer(
                r"(?:[一-鿿]{2,8}(?:环节|分系统|子系统|作业规程|作业流程|操作规程|应急预案|工作站)|[一-鿿]{2,8}(?:规程|资产|控制|手册|报告|软件)(?=$|[0-9，,：:。；;、的]))",
                q,
            ):
                yield 84 if re.search("系统|环节|规程", m[0]) else 79, clip(q, m[0], 6)
    for q in quotes:
        for m in re.finditer(r"([一-鿿]{2,5})\1", q):
            yield 87, clip(q, m[0], 7)
    if family == "主语变化":
        yield 100, " | ".join(quotes[:3])
        return
    if family == "括号":
        q = clean(row["context"])
        ordinal = bool(re.search(r"(?:^|[。；;])\d{1,2}[)）]", q))
        yield 58 if ordinal or len(q) < 15 else 76, q[:128]
        return
    if family in ("共同修改", "响应替换"):
        a, b = ex.get("before", ""), ex.get("after", "")
        for c in ex.get("comparisons", ex.get("contexts", [])):
            q = clean(c.get("response", ""))
            base = clean(c.get("requirement", ex.get("requirement", "")))
            if base and q != base:
                from difflib import SequenceMatcher

                for tag, i, j, k, h in SequenceMatcher(None, base, q, autojunk=False).get_opcodes():
                    if tag != "equal" and max(j - i, h - k) <= 12:
                        yield (
                            76 if re.search("[一-鿿]", q[k:h] + base[i:j]) else 71,
                            base[max(0, i - 7) : j + 7] + "→" + q[max(0, k - 7) : h + 7],
                        )
            for dup in re.finditer(r"([一-鿿]{2,4})\1", q):
                if dup[0] not in base:
                    yield 90, clip(q, dup[0], 10)
            if a and b and len(a) == len(b) == 1 and re.search("[一-鿿]", a + b):
                for m in re.finditer(re.escape(b), q):
                    if m.start() and m.end() < len(q) and q[m.start() - 1] + a + q[m.end()] in base:
                        yield 85, a + "→" + clip(q[m.start() - 1 : m.end() + 7], b, 6)
        yield (
            max(row["priority"], 78),
            a + "→" + b + " " + clip(clean(ex.get("requirement")), a, 11) + " / " + (clean((ex.get("comparisons") or ex.get("contexts") or [{}])[0].get("response", ""))[:32]),
        )
        return
    if family in ("语句", "合同语句"):
        for t in targets:
            q = next((q for q in quotes if t in q), "")
            if q:
                overlap = any(u != t and len(u) == 2 and (u + t[-1] in q and u[-1] == t[0] or t + u[-1] in q and t[-1] == u[0]) for u in targets)
                yield (
                    84 if overlap else 81 if len(targets) == 1 else 79 if family == "语句" else 74,
                    clip(q, t, 7),
                )
        if not targets:
            yield 56, x[:44]
        return
    if family in ("地址", "标题", "表名", "关联主体", "主体", "机构"):
        t = max(targets, key=len, default="")
        yield (
            max(80, row["priority"]) if family != "标题" else 78,
            clip(
                next((q for q in quotes if t in q), x),
                t,
                20 if family in ("主体", "机构") else 4,
            ),
        )
        return
    if family in ("条款", "重字", "参照"):
        pairs = ex.get("reference", {}).get("shared_changes", [])
        changes = "、".join(left_word + "→" + r for left_word, r in pairs) or "、".join(targets)
        if family == "条款":
            for left_word, r in pairs:
                if r and len(r) <= 12 and re.search("[一-鿿]", r):
                    yield 93, left_word[:22] + "→" + clip(x, r, 9)
        yield (
            row["priority"],
            changes[:128] + " " + clip(x, max(targets, key=len, default="").split("→")[-1], 20),
        )
        return
    if family == "名称编号":
        t = re.search(r"[一-鿿]{1,5}共和国.{0,15}法|[A-Za-z]{2,}[A-Za-z0-9-]{6,}", x)
        yield (
            82 if t and "法" in t[0] else 79 if t else 65,
            clip(x, t[0], 9) if t else x[:28],
        )
        return
    pairs = [(e["before"], e["after"]) for e in ex.get("differences", []) if e["before"] and e["after"] and len(e["before"] + e["after"]) <= 24]
    if pairs:
        for a, b in pairs:
            if (
                len(a) == len(b)
                and 1 <= len(a) <= 3
                and re.fullmatch("[一-鿿]+", a + b)
                and not re.fullmatch(
                    r"(?:我方|本公司|投标人|我司|甲方|乙方|公司|单位|供应商|投标方|我|方|司)",
                    a,
                )
            ):
                around = []
                for t in (a, b):
                    for q in quotes:
                        if t not in q:
                            continue
                        around.append(clip(q, t, 5))
                        if q.count(t) > 1:
                            around.append(clip(q[::-1], t[::-1], 5)[::-1])
                        break
                common_context = any(s[:4] == t[:4] and s[-4:] == t[-4:] and min(len(s), len(t)) >= 10 and s != t for s in around for t in around)
                yield (
                    83 if len(a) == 1 and common_context else 78,
                    "↔".join(dict.fromkeys(around)),
                )
        txt = "、".join(a + "↔" + b for a, b in pairs)
        pieces = [clip(q, t, 6) for a, b in pairs[:4] for t in (a, b) for q in [next((q for q in quotes if t in q), "")] if q]
        yield 77 if len(pairs) > 1 else 61, txt[:70] + " " + " ".join(pieces)[:92]
    if family in ("专项共句", "长段", "局部异文", "局部改写", "成组替换"):
        for q in quotes[:2]:
            for m in re.finditer(
                r"(?:(?:严禁|必须|不得|应当|不允许|才[能向可]|保障|禁止|保证|务必)[^，,。；;]{5,26}|[一-鿿]{2,10}(?:子系统|分系统|工作站|软件|环节|流程|控制|保养|手册|资产|报告)(?=[，。、,；;：:]|$))",
                q,
            ):
                yield 76, clip(q, m[0], 5)
    if family in ("专项共句", "长段") or not pairs:
        yield row["priority"], x[:48]


def disk_index(index):
    """Put small identity fields and the navigation before large bodies for offset-zero reads."""
    prefix = {k: index[k] for k in ("audit_run_id", "rule_id", "code_status", "result_navigation") if k in index}
    return {**prefix, **index}


def navigation(rows, evidence, root, rid, limit=38000, *, collections=None):
    proof = {e["evidence_id"]: e for e in evidence}
    picks = {}
    families = Counter()
    for i, row in enumerate(rows):
        fam = row["family"]
        for j, ex in enumerate(row.get("examples") or [row]):
            ev = [proof[r] for r in ex.get("evidence_refs", [])]
            ids = tuple(sorted({e["document_id"] for e in ev}))
            places = ",".join(dict.fromkeys(e["document_id"] + ":" + ",".join(map(str, e.get("physical_pages") or [e.get("page") or "?"])) for e in ev))
            families[fam] += 1
            for rank, body in excerpts(row, ex, ev):
                if not body:
                    continue
                if rank >= 85 and len(body) > 256 and fam != "主语变化":
                    body = body[:256]
                if fam == "括号" and rank == 76 and re.search("[一-鿿]{5,}", body) and len(re.findall("[()（）]", body)) >= 3:
                    rank = 84
                if rank == 79 and fam in ("合同语句", "语句") and re.search("[，、。；,;]", body) and len(body) < 15:
                    rank = 80
                # Compress recurring windows of the same term. The underlying examples remain addressable.
                term = (
                    next(
                        (t for t in ex.get("focus", ()) if t in body and len(t) == 2),
                        None,
                    )
                    if rank in (79, 74, 81, 84)
                    else None
                )
                sig = (
                    fam,
                    body if term is None else (term, clip(body, term, 3)),
                    ids if rank >= 90 else (),
                )
                line = f"{i}.{j} " + (places[:90] + " " if rank >= 85 else "") + body
                if sig not in picks or (rank, -len(line)) > (
                    picks[sig][0],
                    -len(picks[sig][1]),
                ):
                    picks[sig] = (rank, line)
    streams = defaultdict(list)
    for (fam, _, _), (rank, line) in sorted(picks.items(), key=lambda kv: -kv[1][0]):
        streams[
            (
                "A" if rank >= 85 else "B" if rank >= 83 else "C" if rank >= 74 else "D",
                fam,
            )
        ].append(line)
    from .shared_anomalies import comparison_lines

    # Spend the existing preview budget. Never evict A-tier evidence for this panel.
    reserved = sum(len(s) + 4 for (tier, _), group in streams.items() if tier == "A" for s in group)
    panel = comparison_lines(rows, proof, lexicon()[0], min(1250, limit - reserved)) if rid in {"M01", "M02", "M07"} and limit > reserved else []
    import json

    # First-record keys answer the computation brief without expanding each collection.
    fields = {k: list(v[0]) for k, v in (collections or {}).items() if k in {"findings", "priority_passages", "secondary_text", "evidence"} and v and isinstance(v[0], dict)}
    field_cost = len(json.dumps(fields, ensure_ascii=False)) + 22
    remaining = limit - sum(len(line) + 4 for line in panel)
    if not fields or field_cost > min(720, remaining - reserved):
        fields = {}
    else:
        remaining -= field_cost
    view = defaultdict(list)
    score = Counter()
    # Small high-signal entry list for triage. All unselected evidence is still addressable.
    key_examples = defaultdict(list)
    for level in "ABCD":
        queue = [(fam, stream) for (tier, fam), stream in streams.items() if tier == level]
        for i in range(max((len(v) for _, v in queue), default=0)):
            for fam, stream in queue:
                if i >= len(stream):
                    continue
                line = stream[i]
                if len(line) + 4 > remaining:
                    continue
                remaining -= len(line) + 4
                view[fam].append(line)
                score[level] += 1
                if level in ("A", "B", "C") and len(key_examples[fam]) < 5:
                    key_examples[fam].append(line.split()[0])
    bounds = {p: len(rows[int(p.split(".")[0])].get("examples") or [None]) - 1 for items in key_examples.values() for p in items}
    return {
        **({"record_fields": fields} if fields else {}),
        **({"shared_anomalies": panel} if panel else {}),
        "first_review_locations": {family: list(dict.fromkeys(positions)) for family, positions in key_examples.items()},
        "last_example_offset_by_location": bounds,
        "addressing": {"findings": "offset=组号，example_offset=组内号，照抄摘录开头的两个十进制整数，点号是分隔符，不是小数点。", "priority_passages": "仅传 offset=独立段落序号、limit=1，省略 example_offset。"},
        "review_focus": dict(view),
        "distinct_preview_targets": len(picks),
        "shown": sum(score.values()),
        "priority_total": sum(len(v) for (tier, _), v in streams.items() if tier == "A"),
        "priority_shown": score["A"],
        "members_by_family": dict(families),
        "group_count": len(rows),
        "index": root + "/facts-index.json",
        "full_result": root + "/complete-code-result.json",
        "how_to_read": (
            "record_fields 为非空集合首条字段（如有）。仅计算交接有规模与结构即可，勿遍历样例。复核按需读 first_review_locations。序号为 findings 零基偏移.组内 example_offs"
            'et。用 audit_read_result(run_id,collection="findings",offset=组号,example_offse'
            "t=组内号) 回查各端原文、文件和页码。短句仅导航。相同提示仅展示一例，低优先线索见 secondary_text。未核不能认定排除。"
        ),
    }


def lookup(root, run_id, collection, offset, example_offset):
    import json

    from bid_audit.runner import read_result

    if collection != "findings" or type(example_offset) is not int or example_offset < 0:
        raise ValueError("Use nonnegative example_offset only for findings")
    summary = json.loads((root / "result.json").read_text())
    if summary.get("run_id") != run_id or summary.get("metrics", {}).get("engine") != "text_focus_v1":
        raise ValueError("Not a current focused run")
    rows = read_result(root, "findings", offset, 1)["items"]
    if not rows:
        raise ValueError(f"Unknown group {offset}; use collection=findings with offset in 0..{summary['collections']['findings']['count'] - 1}, or read the overview if empty")
    g = rows[0]
    items = g.get("examples") or [g]
    if example_offset >= len(items):
        raise ValueError(f"Unknown example {example_offset}; group {offset} has {len(items)} examples. Valid example_offset=0..{len(items) - 1}. Use the exact pair shown in first_review_locations.")
    item = items[example_offset]
    refs = set(item.get("evidence_refs", []))
    found = []
    with (root / "evidence.jsonl").open() as f:
        for line in f:
            v = json.loads(line)
            if v["evidence_id"] in refs:
                refs.remove(v["evidence_id"])
                found.append(v)
                if not refs:
                    break
    if refs:
        raise ValueError("Missing original evidence")
    result = dict(
        run_id=run_id,
        collection=collection,
        offset=offset,
        example_offset=example_offset,
        items=[item],
        evidence=found,
    )
    if len(json.dumps(result, ensure_ascii=False)) > 60000:
        return dict(
            run_id=run_id,
            collection=collection,
            offset=offset,
            example_offset=example_offset,
            oversized=True,
            evidence_refs=item.get("evidence_refs", []),
            source_file="/mnt/user-data/outputs/bid_audit/" + run_id + "/findings.jsonl",
            how_to_read="Use read_file offsets and audit_read_result for individual evidence rows",
        )
    return result
