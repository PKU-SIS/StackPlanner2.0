"""Supplementary paragraph review. Never remove or reclassify individual findings."""

from collections import defaultdict, Counter
from difflib import SequenceMatcher
from itertools import combinations
import re
from .core import groups
from .focus_match import FORM, CONTRACT, PRIVATE
from .structured_text import blocks

SPACE = re.compile(r"\s+")
MARKS = re.compile(r"[:：][,，;；]|[。！？，；、]{2,}|[.．]、|。[)）][，,]")
LETTERS = re.compile(r"[一-鿿]")
BOUNDARY = re.compile(r"[。！？；;]")


def _windows(text):
    return {text[i : i + 14] for i in range(len(text) - 13)}


def align(left, right, public):
    """Return bounded, monotonic matches with actual wording on both sides."""
    chains = []
    if left == right:
        chains = [[(0, 0, len(left))]]
    else:
        for i, j, n in SequenceMatcher(
            None, left, right, autojunk=False
        ).get_matching_blocks():
            if n < 9:
                continue
            if chains:
                a, b, previous_length = chains[-1][-1]
                if max(i - a - previous_length, j - b - previous_length) <= 42:
                    chains[-1].append((i, j, n))
                    continue
            chains.append([(i, j, n)])
    for chain in chains:
        i, j, _ = chain[0]
        p, q, n = chain[-1]
        a, b = left[i : p + n], right[j : q + n]
        count = sum(h[2] for h in chain)
        if count < 60 or len(LETTERS.findall(a)) < 45:
            continue
        ratio = 2 * count / (len(a) + len(b))
        longest = max(h[2] for h in chain)
        abnormal = sorted(set(MARKS.findall(a)) & set(MARKS.findall(b)))
        continuous = min(len(BOUNDARY.findall(t)) for t in [a, b]) >= 3
        if not (
            longest >= 100
            or abnormal
            or (ratio >= 0.85 and (min(len(a), len(b)) >= 150 or continuous))
        ):
            continue
        if ratio < 0.8:
            # Keep strong exact subsegments even if joined material diverges.
            for x, y, s in chain:
                if s >= 100:
                    yield from align(left[x : x + s], right[y : y + s], public)
            continue
        # Test public coverage of shared windows only; punctuation is preserved for review.
        common = _windows(a) & _windows(b)
        if not common or len(common - public) < max(24, 0.52 * len(common)):
            continue
        yield (
            a,
            b,
            dict(
                matched=count,
                similarity=round(ratio, 3),
                punctuation=abnormal[:3],
                continuous=continuous,
            ),
        )


def _pages(ctx, d):
    papers = defaultdict(list)
    for b in blocks(ctx, d):
        pg = b["page"]
        if pg is None and b["physical_pages"]:
            pg = b["physical_pages"][0]
        if b["source_channel"] == "original_text":
            lines = b["text"].strip().splitlines()
            if lines and lines[0].strip().isdigit() and len(lines[0].strip()) <= 5:
                lines = lines[1:]
            while lines and re.search(
                r"20\d\d[-/]\d{1,2}[-/]\d{1,2}\s+\d{1,2}:\d\d:\d\d\s*$", lines[-1]
            ):
                lines.pop()
            b = dict(b, text="\n".join(lines))
        if b["text"]:
            papers[pg, b["source_channel"]].append(b)
    result = {}
    for (pg, channel), rows in papers.items():
        text = "".join(SPACE.sub("", b["text"]) for b in rows)
        if (
            channel != "original_text"
            and len(LETTERS.findall(result.get(pg, ("",))[0])) >= 75
        ):
            continue
        pages = sorted({n for b in rows for n in b["physical_pages"]})
        result[pg] = (text, pages, channel)
    return result


def _anchors(s):
    for t in re.split(r"[。，！？、：；;:,（）()\[\]]", s):
        if len(t) >= 10 and len(LETTERS.findall(t)) >= 8:
            yield t[:32]
            if len(t) > 35:
                yield t[-24:]


def _context(pages, pg):
    text, ns, channel = pages[pg]
    if pg is not None and pg + 1 in pages and not any(n > pg for n in ns):
        following, n2, c2 = pages[pg + 1]
        if c2 == channel and len(text) < 1600:
            text += following[:650]
            ns = ns + n2
    return text[:2400], ns, channel


def groups_for_review(ctx):
    out = []
    for scope, docs in groups(ctx.documents("bid")).items():
        if len({d["bidder"] for d in docs}) < 2:
            continue
        refs = [
            d
            for d in ctx.documents("tender", "public_template")
            if (d["round"], d["lot"]) == scope
        ]
        public = set()
        for d in refs:
            for b in blocks(ctx, d):
                public.update(_windows(SPACE.sub("", b["text"])))
        docs_by_id = {d["id"]: d for d in docs}
        pages = {d["id"]: _pages(ctx, d) for d in docs}
        hits = defaultdict(set)
        for doc, items in pages.items():
            for pg, (s, _, _) in items.items():
                if len(s) < 48:
                    continue
                for tag in sorted(set(_anchors(s))):
                    if (len(tag) < 14 or tag[:14] not in public) and len(
                        hits[tag]
                    ) < 13:
                        hits[tag].add((doc, pg))
        votes = Counter()
        for tag, places in hits.items():
            if len(places) > 12:
                continue
            for a, b in combinations(sorted(places, key=str), 2):
                if docs_by_id[a[0]]["bidder"] != docs_by_id[b[0]]["bidder"]:
                    votes[a, b] += 1
        for (a, b), n in votes.most_common(480):
            if n < 2:
                break
            windows = [_context(pages[d], p) for d, p in (a, b)]
            for x, y, info in align(windows[0][0], windows[1][0], public):
                if (
                    FORM.search(x + y)
                    or CONTRACT.search(x + y)
                    or re.search(
                        r"序号姓名|本文来源|责任编辑|发布机构|纳税人识别|银行账号", x
                    )
                ):
                    continue
                if not all(
                    q[:12] in pages[d][p][0] for (d, p), q in zip((a, b), (x, y))
                ):
                    continue
                sources = []
                for (d, p), q, (_, ns, ch) in zip((a, b), (x, y), windows):
                    base, loc, _ = pages[d][p]
                    sources.append(
                        dict(
                            document_id=d,
                            bidder=docs_by_id[d]["bidder"],
                            pages=loc if q in base else ns,
                            channel=ch,
                            quote=q,
                        )
                    )
                out.append(dict(kind="连续正文", sources=sources, **info))
    return out


def select_passages(rows, rule):
    def rank(r):
        q = r["sources"][0]["quote"]
        native = all(s["channel"] == "original_text" for s in r["sources"])
        return (
            bool(r["punctuation"]),
            native,
            bool(
                re.search(
                    r"(?:项目|服务|履约|检查|质量|实施|措施|方案|流程|管理|安排|应急|组织|落实|具体工作)",
                    q,
                )
            ),
            r["similarity"] >= 0.98,
            bool(PRIVATE.search(q)),
            r["continuous"],
            min(650, r["matched"]),
        )

    selected = []
    used = Counter()
    for row in sorted(rows, key=rank, reverse=True):
        q = row["sources"][0]["quote"]
        # Delimiters inserted while flattening tables are not literal punctuation.
        if any(s["channel"] != "original_text" for s in row["sources"]):
            if q.count("；") >= max(4, len(q) // 28):
                continue
        if re.search(
            r"无形资产|股本|实收资本|损益表|营业外支出|计提折旧|商品所有权|股份支付|所有者权益|金融资产|营业收入|记者|快报讯|网站地图|版权所有|来源[:：]|https?://",
            q,
        ):
            continue
        if len(re.findall(r"\d{7,}", q)) > 2:
            continue
        if rule == "M08" and not row["punctuation"]:
            continue
        pair = tuple(v["document_id"] for v in row["sources"])
        if used[pair] >= 2:
            continue
        q = row["sources"][0]["quote"]
        if any(
            pair == tuple(v["document_id"] for v in old["sources"])
            and (
                q[:48] in old["sources"][0]["quote"]
                or old["sources"][0]["quote"][:48] in q
            )
            for old in selected
        ):
            continue
        if not row["punctuation"] and not PRIVATE.search(q) and not row["continuous"]:
            continue
        used[pair] += 1
        selected.append(row)
        if len(selected) >= 6:
            break
    return selected
