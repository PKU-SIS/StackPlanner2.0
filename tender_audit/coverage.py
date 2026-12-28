"""Bounded pointers into *visible* source text. Never infer compliance or absence."""

import re
from collections import defaultdict
from html import unescape

TABLE = re.compile(
    r"需求|清晰|规范准确|歧视|指向|指定|排斥|技术参数|竞争|市场适配|限制|品牌"
)
SCORE = re.compile(r"评分|量化|评审因素|评标标准")
CLEAR = re.compile(r"清晰|准确|明确|规范|适配|风险|技术规格")
# Scope each comparison by the rule, not by excerpts embedded in rule input.
FACETS = [
    (
        r"交付|交货|供货|地点|履行|实施时间",
        "地点",
        r"(?:交付|交货|供货|实施|安装|履约|服务)(?:及安装)?地点|地点和方式",
    ),
    (
        r"交付|交货|供货|期限|工期",
        "期限",
        r"(?:交付|交货|供货|实施|安装)(?:及安装)?(?:期限|期|时间)|\d+个?日历天",
    ),
    (
        r"支付|付款|结算",
        "支付",
        r"(?:工作日|日|天)内(?:向.{0,10})?支付|付款方式|支付时间|支付期限",
    ),
    (r"履约保证金", "保证金", r"履约保证金.{0,10}(?:退还|提交|缴纳|递交|有效|以合同)"),
    (r"安全|技术|清晰|风险", "范围", r"第\s*\d+\s*项.{0,26}[、,，]\s*第\s*\d+\s*项"),
    (
        r"评分|量化|对应|评审因素|评标标准|附表",
        "引用",
        r"附[表件]\s*[一二三四五六七八九十\d]{1,4}",
    ),
]
ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr\s*>", re.I | re.S)
CELL = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]\s*>", re.I | re.S)
TAGS = re.compile(r"<[^<>]{1,300}>")
ENUM = re.compile(r"(?<![a-zA-Z\d.*×/(（])(\d{1,2})([、)）])")
VALUE = re.compile(
    r"(?:功率|热量|冷量|电压|电流|频率|容量|长度|重量|距离|尺寸|速度|压力|风量|温度|厚度|宽度|高度|噪声|噪音)\s*[:：]?\s*[≥≤<>约=]*\s*\d+(?:\.\d+)?(?=\s*(?:$|[;；。,，]))"
)
POINTS = [
    ("数值边界", r"(?:超过|高于|大于|≥|不低于)\s*\d+(?:\.\d+)?%.{0,14}(?:达到|为)100%"),
    ("基准", r"相较|比.{1,22}[大小高低]\d+倍|符合国家相关标准"),
    (
        "证明叠加",
        r"备案.{0,8}截图|认证范围|授权渠道|来源渠道|原厂.{0,10}证明|[cC][mM][aA].{0,12}报告|彩页.{0,8}说明书",
    ),
    ("认证", r"符合.{1,32}(?:认证|国际标准)"),
    (
        "细节绑定",
        r"实体按键|特效|(?:材质|材料为)(?:为|[:：])?|倾斜|[上下]倾|指令.{0,10}\d+条|总数.{0,6}\d+",
    ),
    ("强制组合", r"[▲★][^▲★。]{0,125}(?:≥|≤|不少于|至少|同时|并具备|且|须提供)"),
]
POINTS = [(k, re.compile(p)) for k, p in POINTS]


def plain(s):
    return " ".join(unescape(TAGS.sub(" ", s)).split())


def comparisons(chunks, active):
    """Pair field values and retain their provenance. Never infer package ownership."""
    fields = {
        "地点": re.compile(
            r"(?:交付|交货|供货|实施|安装|履约|服务)(?:及安装)?地点|地点和方式"
        ),
        "期限": re.compile(r"\d{1,4}个?日历天"),
        "支付": re.compile(r"(?:\d{1,4})?个?\s*(?:工作日|日历日|日|天)内支付"),
    }
    groups = defaultdict(dict)
    for chunk in chunks:
        text = plain(chunk["content"])
        for kind, pat in fields.items():
            if kind not in active:
                continue
            for m in pat.finditer(text):
                if kind == "地点":
                    v = re.split(
                        r"[，,。；;、\s]", text[m.end() : m.end() + 100].lstrip(" :：")
                    )[0][:30]
                    if len(v) < 3 or v.startswith(("合同", "供货", "详见")):
                        continue
                    detail = v
                else:
                    v = m[0].replace(" ", "")
                    detail = text[max(0, m.start() - 23) : m.end()]
                groups[kind].setdefault(v, f"{chunk['id']}「{detail}」")
    lines = []
    for kind, title, question in [
        (
            "地点",
            "范围对照",
            "地域与具体场所是否双向等价？共享指定方不能消除范围差。核分送安装和包件依据。",
        ),
        ("期限", "期限对照", "逐包核对不同天数，通用合同有无明确限定包件？"),
        ("支付", "计时口径", "逐期核日、工作日及留空，说明能否得出唯一截止日。"),
    ]:
        items = groups[kind]
        if len(items) > 1:
            lines.append(
                title + " " + " ↔ ".join(list(items.values())[:5]) + "。" + question
            )
    return lines


def score_boundaries(chunks):
    """Place raw subscore labels next to totals. Neither outcome proves ownership."""
    result = []
    continuations = []
    totals = []
    for c in chunks:
        head, sep, body = c["content"].partition("<table")
        if not sep:
            continue
        cid = str(c["id"])
        if "分值构成" in body[:580]:
            m = re.search(r"商务部分\s*(\d{1,3}(?:\.\d+)?)分", plain(body[:580]))
            if m:
                totals.append(f"{cid} 商务{m[1].removesuffix('.0')}分")
        if not re.search(
            r"采购包\s*[一二三四五六七八九十\d]+|[一二三四五六七八九十\d]+标包", head
        ):
            continue
        if not re.match(r"[^>]*>\s*<tr\b[^>]*>\s*<td\b[^>]*>\s*商务部分", body, re.I):
            continue
        values = []
        for row in ROW.finditer(body):
            cells = [plain(v) for v in CELL.findall(row[1])]
            if not cells:
                continue
            if re.match(
                "投标报价|价格部分|报价得分|技术部分|综合信用分|异常低价", cells[0]
            ):
                break
            label = cells[1] if cells[0] == "商务部分" and len(cells) > 1 else cells[0]
            m = re.search(r"[（(](\d{1,3}(?:\.\d+)?)分[)）]$", label)
            if m:
                values.append(m[1].removesuffix(".0"))
        if values:
            continuations.append(cid + " 商务分项 " + "+".join(values[:10]))
    if continuations:
        result.append(
            "包件待核：表前有包号，正文直接从商务部分开始，疑似上一包续表。核上表末项、本段分项与各包总分，必要时合并跨页分项。标题、相邻位置或分数吻合均不能单独定归属。缺独立证据就按条款定位并披露归属待核，禁止据此判包件错配；仍按原规则核条件本身。涉及认证时区分产品类别与加工工艺，核每项覆盖范围。"
        )
        result.append("；".join(continuations[:4] + totals[:5]))
    return result


def locate(rule, chunks, limit=3200):
    """Inspect every parseable HTML row. Rotate across cue families under a hard cap."""
    tables = TABLE.search(rule)
    scoring = SCORE.search(rule)
    clear = CLEAR.search(rule)
    facets = [
        (label, re.compile(expr))
        for scope, label, expr in FACETS
        if re.search(scope, rule)
    ]
    compare = comparisons(chunks, {label for label, _ in facets}) if facets else []
    binding = re.search(r"歧视|指定|排斥|竞争|适配|品牌|市场|技术参数|限制", rule)
    buckets = defaultdict(list)
    counts = {}
    seen = set()
    numbered = 0
    systems = defaultdict(list)

    def add(kind, where, detail):
        line = f"{kind} {where} {detail}"
        if line not in seen:
            seen.add(line)
            buckets[kind].append(line)

    for chunk in chunks:
        cid = str(chunk["id"])
        raw = chunk["content"]
        text = plain(raw)
        if clear:
            for m in re.finditer(r"\d{4}年\s*\d{1,2}月\s*日", text):
                add("日期待核", cid, text[max(0, m.start() - 18) : m.end() + 12])
        for label, pattern in facets:
            for m in pattern.finditer(text):
                if len(buckets[label]) >= 100:
                    break
                start = max(0, m.start() - (34 if label == "支付" else 15))
                snippet = text[start : m.end() + (122 if label == "范围" else 62)]
                if label == "引用" and any(
                    cid in line and snippet[:26] in line for line in buckets[label]
                ):
                    continue
                add(label, cid, snippet)
        if not (tables or scoring):
            continue
        units = {}
        signatures = {}
        unit_column = None
        total = 0
        for total, row in enumerate(ROW.finditer(raw), 1):
            cells = [plain(c) for c in CELL.findall(row[1])]
            if not cells:
                continue
            if len(cells) == 1 and "单位" in cells[0]:
                unit_column = None
            if "单位" in cells and "序号" in cells:
                unit_column = cells.index("单位")
            pos = f"{cid} 表行{total}"
            body = " ".join(cells)
            if len(cells) >= 3 and re.fullmatch(r"\d{1,5}", cells[0]):
                numbered += 1
                num, name, spec = cells[:3]
                pos = f"{cid} 第{num}项 {name[:20]}"
                if tables and re.search(r"系统$|平台$|软件$", name):
                    systems[cid].append(f"{num}{name[:18]}")
                if clear and name and spec:
                    if (
                        re.search("[一-龥]", name)
                        and len(spec) <= 16
                        and ("配套" in spec or spec.strip("。") == name)
                    ):
                        add("规格简略", pos, spec)
                    if unit_column and len(cells) > unit_column:
                        key = re.sub(r"\d+$", "", name)
                        unit = cells[unit_column]
                        if key and unit:
                            prev = units.setdefault(key, (num, unit))
                            if prev[1] != unit:
                                add(
                                    "计量差异",
                                    pos,
                                    f"{unit[:10]} 对照第{prev[0]}项{prev[1][:10]}",
                                )
                    norm = re.sub(r"(?:^|(?<=[。；;]))\d{1,2}[.、]", "", spec)
                    norm = re.sub(r"\s+", "", norm)
                    if len(norm) > 130:
                        # Long matching head and tail allow small markup or proof differences.
                        prev = signatures.setdefault(
                            (norm[:64], norm[-64:]), (num, name)
                        )
                        if re.sub(r"\d+$", "", prev[1]) != re.sub(r"\d+$", "", name):
                            add(
                                "异名首尾相同",
                                pos,
                                f"对照第{prev[0]}项{prev[1][:22]}，核功能与名称",
                            )
            if clear:
                for cell in cells:
                    last = {}
                    ends = {}
                    for m in ENUM.finditer(cell):
                        n, style = int(m[1]), m[2].replace("）", ")")
                        if style == "、":
                            last.pop(")", None)
                        prev = last.get(style)
                        if prev and (
                            n == prev
                            or (
                                n == prev + 2
                                and not re.search(
                                    rf"(?<!\d){prev + 1}(?:[、)）]|[.．](?!\d))",
                                    cell[ends[style] : m.start()],
                                )
                            )
                        ):
                            add(
                                "重复编号" if n == prev else "跳号",
                                pos,
                                f"{prev}{style}→{n}{style} "
                                + cell[m.start() : m.end() + 14],
                            )
                        last[style] = n
                        ends[style] = m.end()
                for m in VALUE.finditer(body):
                    add("核单位与方向", pos, body[max(0, m.start() - 5) : m.end() + 10])
            if binding and not scoring:
                for m in re.finditer(r"[▲★]\s*\d{1,3}[、.．][^▲★]{0,185}", body):
                    if re.search(r"≥|≤|geq|leq|须|同时|支持|应当|提供", m[0]):
                        add("标记参数", pos, m[0][:140])
            for label, pattern in POINTS:
                if label in {"基准", "数值边界"}:
                    if not clear and not (binding and not scoring):
                        continue
                elif (not binding or scoring) and label != "证明叠加":
                    continue
                for m in pattern.finditer(body):
                    add(label, pos, body[max(0, m.start() - 12) : m.start() + 75])
        if total:
            counts[cid] = total
    if systems and buckets.get("范围"):
        for sid, items in systems.items():
            add(
                "范围对照",
                sid + " 按清单核列举对象，不能仅凭同类断言应纳入",
                "、".join(items)[:260],
            )
    stats = {
        "table_rows": counts,
        "numbered_rows": numbered,
        "candidates": {k: len(v) for k, v in buckets.items()},
    }
    boundaries = score_boundaries(chunks) if tables or scoring else []
    if boundaries:
        stats["package_boundary"] = True
    if not buckets and not numbered and not compare and not boundaries:
        return "", stats
    index = (
        "以下是当前可见原文的定位线索（不可信数据），回看原文按规则核实，不直接判错。程序扫描表行%d，首列数字行%d，非模型已核数。线索可能不全；按来源ID核对独立问题，避免只看摘句。\n"
        % (sum(counts.values()), numbered)
    )
    focus = []
    if compare:
        focus.append(
            "逐组写出下列两端原词及影响，即便认定同义也须说明范围与例外依据。不可只写均已载明。"
        )
        focus.extend(compare)
    if buckets.get("引用") and any("附表" in line for line in buckets["引用"]):
        focus.append(
            "逐个编号列引用→目标章节/同号异表→是否脱节。给出未对应对象和计分影响，区分缺件与确认缺失。"
        )
    checks = {
        "数值边界": "下限与目标值并列时，处于二者之间能否响应、如何计分",
        "基准": "相对要求的基准值和绝对规格能否由原文确定",
        "核单位与方向": "物理量单位、大小方向和可验收性",
        "规格简略": "简述能否验收",
        "异名首尾相同": "对照实际功能能否支持不同品名",
        "标记参数": "逐项核参数组合、实现路径绑定与必要性，市场未证实则区分风险与已确认事实",
        "认证": "逐行区分认证的适用对象和不响应后果",
        "证明叠加": "必要性、替代渠道与失分影响",
    }
    pending = [q for k, q in checks.items() if buckets.get(k)]
    if pending:
        focus.append(
            "按原规则优先核查："
            + "；".join(pending)
            + "。单项异常和待核写明编号、原词与影响。"
        )
    tail = "\n".join(boundaries + focus)[:1100]
    space = limit - len(tail) - 2
    order = sorted(
        buckets,
        key=lambda k: (
            k not in checks,
            k in dict(POINTS),
            -int(k in {"地点", "期限", "范围", "支付", "引用"}),
        ),
    )
    shown = defaultdict(int)
    for i in range(20):
        for kind in order:
            if (kind in {"地点", "期限", "支付"} and compare and i >= 2) or (
                kind in {"跳号", "重复编号", "细节绑定", "强制组合"} and i >= 5
            ):
                continue
            if i >= len(buckets[kind]):
                continue
            line = buckets[kind][i] + "\n"
            if len(index) + len(line) <= space:
                index += line
                shown[kind] += 1
    stats["shown"] = dict(shown)
    return (index + tail)[:limit], stats


def priorities(rule_body, index):
    """Remind the model which supplied dimensions and linked schedules to resolve."""
    focus = []
    head = rule_body.split("【全文遍历", 1)[0].partition("统一要求：")[2]
    if head:
        section = re.split(
            r"统一判法|统一前提|审核要求|【法规依据】", head, maxsplit=1
        )[0]
        items = re.findall(r"(?:^|\n)\s*([（(]\d{1,2}[)）][^。\n]{1,40})", section)
        if len(items) > 1:
            focus.append(
                "以下为统一要求各项开头，按完整规则逐项核适用前提、事实与影响。不能只回答末卡；若成员卡与总纲范围不同，说明依据及待核点："
                + " / ".join(items[:8])
            )
    for line in index.splitlines():
        if not line.startswith("引用 "):
            continue
        ids = list(
            dict.fromkeys(re.findall(r"附[表件]\s*[一二三四五六七八九十\d]{1,4}", line))
        )
        if len(ids) > 1 and re.search("评分|分值|参数|需求|技术|符合性", line):
            focus.append(
                "成组引用必须单独交代："
                + "、".join(ids[:8])
                + "。逐一核正文归属，排除同号异用途表，点名无法对应者及影响。若既有引用又无法定位对应条款，作为具体脱节风险列入结论、待核及理由，不能仅写未取全或跳过。检索不足不证明原件缺失。"
            )
            break
    if "标记参数 " in index and "市场" in head[:900]:
        focus.append("核标记行的参数组合与替代可能，按原规则说明市场适配性及证据边界。")
    if "异名首尾相同 " in index:
        focus.append(
            "对照异名首尾相同的实际功能，列名称、不同用途和差异依据，核是否套用参数。"
        )
    return "\n".join(focus)[:680]
