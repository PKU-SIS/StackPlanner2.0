"""Evidence prioritisation for opt-in HTML review. No model, answer file or project names."""

import re
import os
from collections import defaultdict
from .focus_match import scan, KEY_CHANGE, PRIVATE, CONTRACT, FORM
from .focus_cache import obtain
from .focus_tables import supplementary
from .structured_text import coverage
from .core import outcome, norm


def matches(ctx):
    rows = list(scan(ctx))
    return {"stats": dict(rows.pop()), "groups": rows}


def shared(ctx):
    return obtain(ctx, "text", matches)


def _locations(row):
    return tuple(
        sorted(
            set(
                (e["document_id"], tuple(e.get("physical_pages") or []))
                for e in row["evidence"]
            )
        )
    )


def _bid(row):
    return tuple(sorted({e["document_id"] for e in row["evidence"]}))


def _stamp(row):
    return tuple(row["scope"]), _bid(row)


def signature(e):
    return (
        e["document_id"],
        tuple(e.get("physical_pages") or []),
        norm(e.get("quote", "")),
    )


def _variants(rows):
    # Count page pairs separately from overlapping windows, not raw alignment multiplicity.
    replacements = defaultdict(set)
    for g in rows:
        if g.get("kind") != "shared_text_review" or g["aligned_chars"] < 22:
            continue
        for d in g["differences"]:
            l, r = d["before"], d["after"]
            if l and r and max(len(l), len(r)) <= 16 and re.search("[一-鿿]", l + r):
                replacements[_stamp(g), tuple(sorted((l, r)))].add(_locations(g))
    return replacements


def _family(g, edits, rule):
    if g["kind"] == "local_anchor_review":
        return (g["family"], g["score"])
    if g["kind"] == "competitor_name_residual":
        return ("主体", 100 if g["score"] == 100 else 72)
    x, y = g["text_a"], g["text_b"]
    n = g["aligned_chars"]
    shared = g.get("reference") or {}
    focus = g["focus"]
    changes = g["differences"]
    public = bool(
        FORM.search(x)
        or FORM.search(y)
        or re.search(
            r"保险单|被保险|承保|保险期间|保险费|保险保险|保险公司|公司公司|信用代码|\.{5}",
            x + y,
        )
    )
    contract = bool(CONTRACT.search(x + y))
    if "文字与公共来源相同但材料语境未能对应" in g["reasons"]:
        return ("参照语境待核", 30)
    if any("机构名" in r for r in g["reasons"]):
        return ("机构", 93 if not contract else 69)
    if shared and any(
        re.search(
            "至少|最少|以上|不得|不低于|必须|禁止|不超过|不大于|仅限|否则|当天|截止|有效期|评审|查询",
            a + b,
        )
        and max(len(a), len(b)) <= 32
        for a, b in shared["shared_changes"]
    ):
        return ("条款", 95 if not contract else 62)
    if "同句重复词" in g["reasons"] and not public:
        return ("重字", 85 if not contract else 64)
    if public:
        return ("公版待核", 20)
    if (
        re.search(
            "《.{0,18}法[》、]|[一-鿿]{3,10}共和国.{1,12}法|(?:文件|项目|采购|招标)编号[:：]?[a-zA-Z0-9-]{7,}",
            x,
        )
        and not shared
    ):
        return ("名称编号", 73)
    if contract and not shared and g["match_mode"] == "literal" and n >= 18:
        return ("合同语句", 50)
    if shared and not contract and g["score"] >= 80:
        return ("参照", 65)
    if focus and any(len(t) == 2 for t in focus) and not shared:
        return ("语句" if not contract else "合同语句", 67 if not contract else 53)
    if contract and n > 50 and changes and PRIVATE.search(x + y):
        return ("合同语句", 55)
    if contract:
        return ("合同", 30)
    if (
        n >= 12
        and g["match_mode"] == "literal"
        and not shared
        and re.search(
            "清洁|卫生|清洗|消毒|维护|操作|防范|保障|监管|技术|故障|运输|清运|施工", x
        )
    ):
        return ("专项共句", 57)
    if (
        12 <= n <= 60
        and changes
        and g["similarity"] >= 0.77
        and any(
            0 < len(z["before"]) <= 3
            and 0 < len(z["after"]) <= 3
            and re.search("[一-鿿]", z["before"] + z["after"])
            for z in changes
        )
    ):
        return ("局部异文", 63)
    if (
        re.search("不得|严禁|禁止|灾害|事故|应急|运输|软件|维护|设备", x)
        and n >= 14
        and g["similarity"] >= 0.8
        and not shared
    ):
        return ("专项共句", 56)
    if changes and n >= 22:
        reps = [
            (d["before"], d["after"])
            for d in changes
            if min(len(d["before"]), len(d["after"])) > 0
            and max(len(d["before"]), len(d["after"])) <= 16
            and re.search("[一-鿿]", d["before"] + d["after"])
        ]
        repeated = [
            (a, b) for a, b in reps if len(edits[_stamp(g), tuple(sorted((a, b)))]) >= 2
        ]
        if repeated:
            g["recurring_edits"] = repeated
            if all(
                re.fullmatch(
                    r"(?:我方|我司|投标人|中标人|供应商|我公司|本公司|本单位|我单位|中标供应商|投标方|我|方|公司)(?:应)?",
                    z,
                )
                for ab in repeated
                for z in ab
            ):
                return ("身份字段", 27)
            return ("成组替换", 76 if rule == "M02" else 61)
        if reps and n >= 45:
            return ("局部改写", 65 if rule == "M02" else 52)
    if shared:
        return ("参照", 50)
    if n >= 60 and (not changes or (n >= 80 and g["similarity"] >= 0.85)):
        return ("长段", 71 if rule == "M01" else 53)
    if n >= 12 and PRIVATE.search(x) and PRIVATE.search(y):
        return ("共句", 50)
    return ("短句", 20)


def _extra(tbl, rule):
    for name in (
        ["aligned", "shared"]
        if rule == "M02"
        else ["shared", "drift", "delimiters"]
        if rule == "M07"
        else []
    ):
        for row in tbl[name]:
            before, after = row.get("before", ""), row.get("after", "")
            ordinary = before in (
                "供应商",
                "投标人",
                "中标人",
                "成交人",
                "中标供应商",
            ) and after in ("我方", "我司", "我公司", "本公司")
            priority = (
                100
                if name == "drift"
                else 88
                if name == "delimiters"
                or (
                    KEY_CHANGE.search(before + after)
                    and re.search("[一-鿿]", before + after)
                    and not ordinary
                )
                else 63
            )
            yield dict(
                row,
                family={
                    "aligned": "响应替换",
                    "shared": "共同修改",
                    "drift": "主语变化",
                    "delimiters": "括号",
                }[name],
                priority=priority,
            )


def select(rows, rule):
    edits = _variants(rows)
    groups = defaultdict(list)
    weak = []
    for g in rows:
        family, p = _family(g, edits, rule)
        g["family"] = family
        g["priority"] = p
        if family in (
            "条款",
            "主体",
            "机构",
            "重字",
            "名称编号",
            "语句",
            "合同语句",
            "地址",
            "标题",
            "表名",
            "关联主体",
            "局部异文",
            "专项共句",
        ):
            pass
        elif (
            family == "成组替换"
            and rule in ("M01", "M02")
            and g["aligned_chars"] >= 40
            and (not g["reference"] or len(g.get("recurring_edits", [])) >= 2)
        ):
            pass
        elif (
            family == "局部改写"
            and rule in ("M01", "M02")
            and g["aligned_chars"] >= 55
            and not g["reference"]
        ):
            pass
        elif (
            family == "长段"
            and (rule == "M01" or g["aligned_chars"] >= 100)
            and not g["reference"]
        ):
            pass
        elif (
            family == "参照"
            and g["priority"] >= 65
            and (rule != "M01" or g["aligned_chars"] > 50)
        ):
            pass
        else:
            weak.append(g)
            continue
        # Treat edits to labels, numbering or measurements without a Chinese wording change as reserve evidence.
        if family in ("专项共句", "局部异文", "成组替换", "局部改写"):
            changes = g["differences"]
            if changes and not any(
                re.search("[一-鿿]", e["before"] + e["after"]) for e in changes
            ):
                weak.append(g)
                continue
        # A common statement across many bidders is one family, each original endpoint remains addressable.
        groups[tuple(g["scope"]), family, _bid(g)].append(g)
    return groups, weak


def _compact_record(g):
    # Only non-evidentiary ranking metadata is dropped.
    return {
        k: v
        for k, v in g.items()
        if v
        and k
        not in {
            "text_a",
            "text_b",
            "non_template_shared_chars",
            "score",
            "scope",
            "match_mode",
            "kind",
            "priority",
            "family",
            "document_a",
            "document_b",
        }
    }


def _card(g):
    ev = []
    seen = set()
    for example in g:
        for e in example["evidence"]:
            if signature(e) not in seen:
                seen.add(signature(e))
                ev.append(e)
    first = g[0]
    return dict(
        kind="text_evidence_group",
        family=first["family"],
        priority=first["priority"],
        document_ids=sorted({e["document_id"] for e in ev}),
        reasons=sorted({reason for item in g for reason in item["reasons"]}),
        examples=[_compact_record(row) for row in g],
        example_count=len(g),
        evidence=ev,
    )


def cards(rows, rule):
    bins, weak = select(rows, rule)
    result = []
    for _, group in sorted(bins.items()):
        # Present related observations together. Do not equate many windows with independent risks.
        group.sort(
            key=lambda g: (
                -g["priority"],
                _bid(g),
                _locations(g),
                -g.get("aligned_chars", 0),
            )
        )
        current = []
        for g in group:
            if current and (
                len(current) >= 36 or current[0]["priority"] != g["priority"]
            ):
                result.append(_card(current))
                current = []
            current.append(g)
        if current:
            result.append(_card(current))
    return result, weak


def project(ctx, rid):
    data, hit = shared(ctx)
    result, weak = cards(data["groups"], rid)
    metrics = dict(data["stats"], engine="text_focus_v1", text_cache_hit=hit)
    if rid != "M01":
        tbl, table_hit = obtain(ctx, "tables", supplementary)
        metrics.update(response_rows_examined=tbl["rows"], response_cache_hit=table_hit)
        result.extend(_extra(tbl, rid))
    # Preserve table edits, but hand them off by actual section and edit type.
    aligned = defaultdict(list)
    unmerged = []
    for r in result:
        if r["family"] in ("共同修改", "响应替换"):
            scope = tuple(
                sorted({(e.get("round"), e.get("lot")) for e in r["evidence"]})
            )
            aligned[scope, r["family"], r["priority"], r.get("section", "")].append(r)
        else:
            unmerged.append(r)
    result = unmerged
    for (_, family, prio, section), items in aligned.items():
        for i in range(0, len(items), 20):
            ex = items[i : i + 20]
            result.append(
                dict(
                    kind="response_change_group",
                    family=family,
                    priority=prio,
                    section=section,
                    examples=ex,
                    example_count=len(ex),
                    evidence=[e for row in ex for e in row["evidence"]],
                )
            )
    result.sort(key=lambda r: -r["priority"])
    # Keep low-signal text and locations as an on-demand collection, outside the initial review.
    reserve = [{"family": g["family"], **_compact_record(g)} for g in weak]
    metrics.update(
        input_channel_coverage=coverage(ctx),
        weak_count=len(reserve),
        groups=len(result),
        group_members=sum(r.get("example_count", 1) for r in result),
    )
    return outcome(
        metrics,
        result,
        "partial",
        limitations=[
            "局部匹配和排序不能保证穷尽。低频词仅供核读，OCR、同页内容、语义归属及模板变体须复核。未给出原件字形或违法认定。"
        ],
        secondary_text=reserve,
    )


def enabled():
    return os.environ.get("COLLUSION_TEXT_FOCUS") == "1"
