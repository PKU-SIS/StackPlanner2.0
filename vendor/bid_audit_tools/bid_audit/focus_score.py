"""Select cross-bid evidence without project-dependent thresholds or any verdict."""

import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from .focus_match import (
    seeds,
    ends,
    FORM,
    CONTRACT,
    PRIVATE,
    ENTITY,
    REPEAT,
    KEY_CHANGE,
    CATALOG,
)
from .reference_context import reference_compatibility
from .shared_lexical_quality import public_vocabulary
from .core import norm
from math import log


def edits(a, b):
    return [
        (a[i:j], b[k:l])
        for op, i, j, k, l in SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
        if op != "equal"
    ]


def words(seq):
    return re.findall(r"[一-鿿]+", seq)


def unusual(text, common, vocab):
    # Vocabulary likelihood for context, not an error dictionary.
    suggestions = []
    for run in words(text):
        n = len(run)
        route = [(0, 0)] * (n + 1)
        for i in range(n - 1, -1, -1):
            route[i] = max(
                (log(vocab.get(run[i:j], 1)) - 18 + route[j][0], j)
                for j in range(i + 1, min(n, i + 6) + 1)
                if j == i + 1 or run[i:j] in vocab
            )
        i = 0
        while i < n:
            j = route[i][1]
            if j == i + 1 and j < n and route[j][1] == j + 1:
                term = run[i : i + 2]
                if term not in vocab and term[0] != term[1] and common[term] <= 10:
                    suggestions.append(term)
            i = j
    return sorted(set(suggestions))


def nearest(u, refs, post):
    if not refs:
        return
    r = u["raw"]
    k = u["k"]
    tally = Counter(j for gram in set(seeds(k, 6)) for j in post.get(gram, ()))
    best = None
    for j, n in tally.most_common(8):
        ref = refs[j]
        s = ref["raw"]
        if len(k) > 30 and n < 2:
            continue
        if r in s:
            return ref, 1.0
        if min(len(r), len(s)) < 0.5 * max(len(r), len(s)):
            continue
        m = SequenceMatcher(None, r, s, autojunk=False)
        if m.quick_ratio() < 0.64:
            continue
        ratio = m.ratio()
        if ratio < 0.64 or (best and ratio <= best[1]):
            continue
        if reference_compatibility(r, s)["status"] != "different_explicit_purpose":
            best = (ref, ratio)
    return best


def proposals(units, owner, stats):
    # Unique literals first. For long/near copies use independent anchors, verify by alignment.
    seen = defaultdict(list)
    for i, u in enumerate(units):
        docset = {owner[d] for d in u["docs"]}
        if len(docset) > 1:
            yield u, u, 1.0
        k = u["k"]
        if len(k) < 12:
            continue
        grams = sorted(set(seeds(k)) | (set(seeds(k, 5)) if len(k) < 48 else set()))
        tally = Counter()
        for g in grams:
            existing = seen[g]
            if len(existing) < 80:
                tally.update(existing)
            elif len(existing) == 80:
                stats["high_frequency_postings"] += 1
            existing.append(i)
        for j, n in tally.items():
            if n < 2 and len(k) >= 30:
                continue
            v = units[j]
            h = v["k"]
            if len(docset) == 1 and all(owner[d] in docset for d in v["docs"]):
                continue
            if not (v["docs"].keys() ^ u["docs"].keys()) and h == k:
                continue
            if min(len(k), len(h)) < 0.6 * max(len(k), len(h)):
                continue
            if n < min(len(h), len(k)) // 24:
                continue
            stats["aligned_pairs"] += 1
            m = SequenceMatcher(None, k, h, autojunk=False)
            if m.quick_ratio() < 0.74 or m.ratio() < 0.74:
                continue
            yield u, v, m.ratio()


def evaluate(ctx, docs, units, refs, refseed, stats, scope, bydoc):
    owner = {d["id"]: d["bidder"] for d in docs}
    vocab = public_vocabulary()
    common = Counter()
    for u in units:
        for run in words(u["raw"]):
            common.update(run[i : i + 2] for i in range(len(run) - 1))
    public = "\0".join(u["raw"] for u in refs)
    project = norm(ctx.manifest.get("project_name", ""))
    for a, b, ratio in proposals(units, owner, stats):
        x = a["raw"]
        y = b["raw"]
        exact = a is b
        if exact and not CHINESE.search(x):
            continue
        if not exact and a["docs"].keys() == b["docs"].keys() and len(a["docs"]) >= 2:
            continue
        for u in (a, b):
            if "ref" not in u:
                u["ref"] = nearest(u, refs, refseed)
        # A containment on one side cannot excuse the other bidder's changes.
        uncertain = a.get("uncertain_context") or b.get("uncertain_context")
        if not uncertain and all(
            u["ref"] and u["ref"][1] == 1 and u["raw"] == u["ref"][0]["raw"]
            for u in (a, b)
        ):
            stats["excluded_equal"] += 1
            continue
        if (
            not uncertain
            and all(
                u["ref"] and u["ref"][1] == 1 and u["raw"] in u["ref"][0]["raw"]
                for u in (a, b)
            )
            and a["ref"][0] is b["ref"][0]
            and x == y
            and not REPEAT.search(x)
            and not KEY_CHANGE.search(x)
            and not re.search(r"[()（）]", x)
        ):
            stats["excluded_reference_fragment"] += 1
            continue
        ev = ends(ctx, a)
        if not exact:
            ev += ends(ctx, b)
        if len({e["bidder"] for e in ev}) < 2:
            continue
        eq = round(min(len(a["k"]), len(b["k"])) * ratio)
        diff = [] if exact else edits(x, y)
        reasons = ["文字与公共来源相同但材料语境未能对应"] if uncertain else []
        focus = []
        score = 20
        if (exact and eq >= 60) or (not exact and eq >= 80 and ratio >= 0.85):
            score = 48 + min(14, eq // 28)
            reasons.append("长段共文" if exact else "近同正文")
        if PRIVATE.search(x) and eq >= 23:
            score += 9
        if diff and eq >= 45 and ratio >= 0.8:
            score = max(score, 54)
            reasons.append("共文中局部替换")
        ref = None
        if a["ref"] and b["ref"] and a["ref"][0] is b["ref"][0]:
            t = a["ref"][0]
            same = sorted(set(edits(t["raw"], x)) & set(edits(t["raw"], y)))
            same = [
                (l, r)
                for l, r in same
                if l.strip("_")
                and (l + r).strip(" .、:()0123456789")
                or (l.isdigit() and r.isdigit())
                or (
                    not l and KEY_CHANGE.search(r) and CHINESE.search(r) and len(r) < 15
                )
            ]
            if same:
                loc = ends(ctx, t)[0]
                ref = {
                    "quote": loc["quote"],
                    "document_id": loc["document_id"],
                    "pages": loc["physical_pages"],
                    "shared_changes": same,
                    "same_clause_verified": False,
                }
                reasons.append("相似参照中的共同改动，须核对同一条款")
                if any(
                    KEY_CHANGE.search(l + r) and max(len(l), len(r)) <= 24
                    for l, r in same
                ):
                    score = max(score, 86)
                    focus.extend(
                        [l + "→" + r for l, r in same if KEY_CHANGE.search(l + r)]
                    )
                else:
                    score = max(score, 55)
        repeat = [m[0] for m in REPEAT.finditer(x) if m[0] in y and m[0] not in public]
        if repeat:
            focus.extend(repeat)
            score = max(score, 84)
            reasons.append("同句重复词")
        for m in ENTITY.finditer(x + " " + y):
            org = m[0]
            if (
                org[-6:] not in project
                and org[-6:] not in public
                and not re.search("委员会|管理局|监督管理", org)
                and not FORM.search(x)
            ):
                focus.append(org)
                score = max(score, 83)
                reasons.append("共同机构名，请核对是否为本次服务对象")
        public_hint = bool(FORM.search(x) or CATALOG.search(x))
        historical = bool(
            CONTRACT.search(x)
            or any(e["material_hint"] == "contract_attachment_identity" for e in ev)
            and CONTRACT.search(y)
        )
        if not public_hint:
            if "suspect" not in a:
                a["suspect"] = unusual(x, common, vocab)
            rare = [w for w in a["suspect"] if w in y and w not in public]
            if rare:
                focus.extend(rare)
                score = max(score, 57)
                reasons.append("共句含低频字串，仅供核读")
        if public_hint or historical:
            reasons.append(
                "合同语境，未证实为本次响应"
                if historical
                else "可能为公共材料，来源未核"
            )
            if score < 80 or public_hint and score < 85:
                score = min(score, 32)
        if not reasons:
            reasons = ["一般共句，来源未核"]
        if not exact and eq < 30 and score < 50:
            if (
                eq < 12
                or ratio < 0.77
                or not any(
                    0 < len(l) <= 3 and 0 < len(r) <= 3 and CHINESE.search(l + r)
                    for l, r in diff
                )
            ):
                continue
        stats["cross_document_matches"] += 1
        yield dict(
            kind="shared_text_review",
            score=score,
            scope=list(scope),
            reasons=reasons,
            focus=sorted(set(focus)),
            text_a=x,
            text_b=y,
            document_a=ev[0]["document_id"],
            document_b=next(
                e["document_id"] for e in ev if e["bidder"] != ev[0]["bidder"]
            ),
            evidence=ev,
            reference=ref,
            differences=[dict(before=l, after=r) for l, r in diff],
            match_mode="literal" if exact else "aligned",
            non_template_shared_chars=0,
            aligned_chars=eq,
            similarity=round(ratio, 4),
        )


CHINESE = re.compile("[一-鿿]")
