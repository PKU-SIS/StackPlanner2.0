"""Scope-local text matching. Preserve literal text and source locations, including punctuation."""

import re
from collections import defaultdict, Counter
from .structured_text import blocks, evidence
from .core import norm, groups
from .quality_signals import name_residuals, _lineage_anchors

SPACE = re.compile(r"\s+")
TOK = re.compile(r"[\w≥≤<>%±]+")
CHN = re.compile("[一-鿿]")
REPEAT = re.compile(r"([一-鿿]{2,5})\1")
ENTITY = re.compile(
    r"[一-鿿]{2,12}(?:大学|学院|中学|小学|人民医院|管理局|卫生院|研究院|委员会)"
)
PRIVATE = re.compile(
    r"保密|紧急|应急|培训|监理|安装|调试|验收|交接|故障|排查|执行|安全|消毒|配送|防护|实施|清洗|清洁|人员|包装|备件|维修|处理|运输|售后|组织|现场|技术|运输|仓库|保洁|管理|质量|操作|保证|设备|项目组"
)
FORM = re.compile(
    r"发证机关|社会信用代码|信用中国|信用公示|企业信用|增值税发票|证书编号|执业资格|资格证书|注册证号|行政许可|会计准则|会计政策|会计估计|递延所得税|公允价值|资产负债表|坏账准备|财务报表|会计师事务所|审计报告|企业所得税|社会保险|参保缴费|审计准则|政府采购网|信用信息|开标一览表|签字盖章"
)
CONTRACT = re.compile(r"甲方|乙方|本合同|合同编号|合同双方|甲乙双方")
KEY_CHANGE = re.compile(
    r"至少|以上|以下|最多|不少于|不得|不低于|必须|禁止|不超过|不大于|仅限|不含|否则|除外|[0-9≥≤<>%]|当天|截止|有效期|时限|之日起|之内|以内|评审|查询"
)
CATALOG = re.compile(r"([.．…·。_])\1{4,}")


def key(s):
    return "".join(TOK.findall(s))


def seeds(s, n=9):
    # Minimizers on overlapping 9-grams. A short exact run contributes at least one anchor.
    if len(s) < n:
        return
    if len(s) <= n + 8:
        yield s[:n]
        yield s[-n:]
        return
    yield s[:n]
    last = ""
    for i in range(0, len(s) - n - 7, 5):
        part = s[i : i + 8 + n - 1]
        token = min(part[t : t + n] for t in range(8))
        if token != last:
            yield token
            last = token
    yield s[-n:]


def split(t):
    # Keep sentence terminals for error checking; remove only white space for comparison.
    for m in re.finditer(r"[^。！？!?；;]+[。！？!?；;]*", t):
        raw = m[0].strip()
        if len(raw) < 8:
            continue
        if len(raw) > 24:
            for q in re.finditer(
                r"[^，,：:。；;、\n]{10,90}(?=[，,：:。；;、\n]|$)", raw
            ):
                if q[0] != raw and CHN.search(q[0]):
                    yield q[0], m.start() + len(m[0]) - len(m[0].lstrip()) + q.start()
        # Avoid quadratic alignments on giant OCR tables.
        for i in range(0, len(raw), 260):
            seg = raw[i : i + 320]
            if len(seg) < 8 or not CHN.search(seg):
                continue
            yield seg, m.start() + len(m[0]) - len(m[0].lstrip()) + i
            if i + 320 >= len(raw):
                break


def all_units(ctx, docs, bydoc):
    # Index normalized full literal units once, retaining votes per independent bidder.
    units = {}
    for d in docs:
        bundle = bydoc[d["id"]]
        anchors = _lineage_anchors(bundle)
        for b in bundle:
            p = min(b.get("physical_pages") or [0])
            prior = next((a for a in reversed(anchors) if a["anchor_page"] <= p), None)
            for quote, off in split(b["text"]):
                raw = norm(quote)
                if len(raw) < 8:
                    continue
                u = units.get(raw)
                if u is None:
                    k = key(raw)
                    if len(k) < 8:
                        continue
                    u = units[raw] = {"raw": raw, "k": k, "docs": {}}
                locs = u["docs"].setdefault(d["id"], {})
                ident = (
                    tuple(b.get("physical_pages", [])),
                    b.get("source_channel"),
                    off,
                    tuple(b.get("chunk_ids") or []),
                )
                if ident not in locs:
                    role = (
                        prior["material_role"]
                        if prior and p - prior["anchor_page"] < 12
                        else "unresolved"
                    )
                    locs[ident] = (d, b, quote, off, role)
    return list(units.values())


def ends(ctx, u):
    result = []
    for doc, loc in sorted(u["docs"].items()):
        d, b, quote, off, role = next(iter(loc.values()))
        e = evidence(ctx, d, b, quote, material_hint=role, source_offset=off)
        if len(loc) > 1:
            e["additional_locations"] = [
                dict(
                    pages=x[1]["physical_pages"],
                    channel=x[1]["source_channel"],
                    chunks=x[1]["chunk_ids"],
                    offset=x[3],
                    material_hint=x[4],
                )
                for x in list(loc.values())[1:]
            ]
        result.append(e)
    return result


def purpose_context(unit):
    # Use nearby headings, not a word in an unrelated page, to disambiguate verbatim clauses.
    from .reference_context import purposes

    for locs in unit["docs"].values():
        for _, block, quote, start, role in locs.values():
            yield role, purposes(block["text"][max(start - 160, 0) : start] + quote)


def equivalent_clause(unit, ref):
    if unit["raw"] != ref["raw"]:
        return False
    contexts = list(purpose_context(ref))
    for role, tags in purpose_context(unit):
        if role == "contract_attachment_identity":
            return False
        if tags and not any(not other or tags & other for _, other in contexts):
            return False
    return True


def scan(ctx):
    from .focus_score import evaluate

    result = []
    stats = Counter()
    for scope, docs in groups(ctx.documents("bid")).items():
        if len({d["bidder"] for d in docs}) < 2:
            continue
        refs = [
            d
            for d in ctx.documents("public_template", "tender")
            if (d["round"], d["lot"]) == (docs[0]["round"], docs[0]["lot"])
        ]
        bydoc = {d["id"]: list(blocks(ctx, d)) for d in docs + refs}
        aliases = name_residuals(docs, bydoc)
        for row in aliases:
            row.update(
                score=100
                if row["context_role"] == "other_bidder_as_execution_subject"
                else 78,
                focus=[row["matched_alias"]],
                reasons=["其他投标人名称出现在正文，请核对材料及主体角色"],
                scope=list(scope),
            )
            result.append(row)
        if not refs:
            stats["scopes_without_public_source"] += 1
        reference = all_units(ctx, refs, bydoc)
        bids = all_units(ctx, docs, bydoc)
        stats["distinct_units"] += len(bids)
        refdict = {u["raw"]: u for u in reference}
        refseed = defaultdict(list)
        for i, u in enumerate(reference):
            for s in set(seeds(u["k"], 6)):
                refseed[s].append(i)
        # Check explicitly bounded project/number blanks against current metadata, never arbitrary slot contents.
        project = norm(ctx.manifest.get("project_name", ""))
        public = "\0".join(norm(b["text"]) for d in refs for b in bydoc[d["id"]])
        slot = "对于项目(项目编号:),我方郑重承诺如下"
        has_slot = slot in public.replace("_", "")
        remaining = []
        for u in bids:
            # Strict literal equality only. Never classify arbitrary blanks by wildcard.
            opening = re.fullmatch(
                r"对于(.{2,200})项目\(项目编号:([A-Za-z0-9_.-]{4,80})\),我方郑重承诺如下[:。]?",
                u["raw"],
            )
            if (
                opening
                and has_slot
                and opening[1] in {project, project.removesuffix("项目")}
                and opening[2] in public
                and re.search(
                    r"(?:采购项目编号|项目编号)[:：]?"
                    + re.escape(opening[2])
                    + r"(?![a-zA-Z0-9-])",
                    public,
                )
            ):
                stats["excluded_verified_fields"] += 1
                continue
            if u["raw"] in refdict:
                if equivalent_clause(u, refdict[u["raw"]]):
                    stats["excluded_literal"] += 1
                    continue
                u["uncertain_context"] = True
                stats["retained_context_conflict"] += 1
            remaining.append(u)
        yield from local_anchors(ctx, docs, bydoc, scope, public)
        yield from evaluate(
            ctx, docs, remaining, reference, refseed, stats, scope, bydoc
        )
    yield from result
    yield stats


def local_anchors(ctx, docs, bydoc, scope, public):
    """Recover partial street addresses, numbered headings, and clauses broken by tables."""
    items = defaultdict(dict)
    patterns = [
        (
            "表名",
            re.compile(
                r"表\s*[0-9]{1,4}[.．、:：]?\s*([一-鿿]{3,24}?(?:列表|参数表|命令列表|功能表|清单|一览表|情况表))"
            ),
        ),
        (
            "地址",
            re.compile(
                r"[一-鿿]{2,16}(?:道|街|路|巷)\d{1,5}号[一-鿿0-9]{0,12}?(?:楼|栋|层|塔|座)\d{1,5}"
            ),
        ),
        (
            "标题",
            re.compile(
                r"(?:^|[\n。\[【])\s*(?:[一二三四五六七八九十0-9.-]{1,6}[、.．]|表\d+[.．]?)?\s*([一-鿿]{4,24})(?=[\n\]】])"
            ),
        ),
        ("关联主体", re.compile(r"[一-鿿]{4,16}(?:有限责任公司|有限公司)")),
    ]
    for d in docs:
        for b in bydoc[d["id"]]:
            raw = b["text"]
            for kind, rx in patterns:
                for m in rx.finditer(raw):
                    term = m[1] if m.lastindex else m[0]
                    if term in public or (
                        kind == "标题"
                        and not PRIVATE.search(term)
                        and not re.search("监测|控制|参数|列表|软件", term)
                    ):
                        continue
                    if kind == "关联主体" and any(term in e["bidder"] for e in docs):
                        continue
                    start = max(0, m.start() - 16)
                    end = m.end() + 28
                    endpoint = evidence(ctx, d, b, raw[start:end], source_offset=start)
                    items[kind, term].setdefault(d["id"], endpoint)
    for (kind, term), sources in items.items():
        if len({s["bidder"] for s in sources.values()}) < 2:
            continue
        yield dict(
            kind="local_anchor_review",
            scope=list(scope),
            family=kind,
            score=79 if kind != "标题" else 64,
            focus=[term],
            evidence=list(sources.values()),
            reasons=[
                "局部锚点，核查共同上下文及本次/历史材料身份；标题相同不构成风险。"
            ],
        )
