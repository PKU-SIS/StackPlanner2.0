"""Check unambiguous price assertions. Never rewrite a report."""

import re
from decimal import Decimal

from bs4 import BeautifulSoup

from .table_grid import table_grid

_LABEL = r"距预算(?:金额|比例)?|占预算(?:比例)?|为预算的|预算的|总(?:报价|价|额)(?:相差|差额|差距|差)|相差|差额"
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_UNIT = r"万元|元|%|％"
_VALUE = (
    r"(?P<op>不超过|不高于|不低于|不少于|至少|至多|高于|超过|大于|低于|不足|小于|约为?|接近|介于|>=|<=|[<>≤≥])?"
    rf"\s*(?P<v>{_NUMBER})\s*(?P<unit>{_UNIT})?"
    rf"(?:\s*(?:至|到|~|～|—|-|与)\s*(?P<hi>{_NUMBER})\s*(?P<u2>{_UNIT})?)?"
    r"\s*(?P<suffix>以上|以下|左右|上下|之间)?"
)
_CLAIM = re.compile(rf"(?P<label>{_LABEL})[\s为：:均各在都]*{_VALUE}")
_HEADER = re.compile(rf"(?P<label>{_LABEL})(?:[（(](?P<unit>{_UNIT})[）)])?$")


def _compare(target, m, unit):
    """True/False only for supported expressions, None for an advisory."""
    op, suffix = m["op"], m["suffix"]
    if (op and op.startswith(("约", "接近"))) or suffix in ("左右", "上下"):
        return None
    scale = 10000 if unit == "万元" else 1
    value = Decimal(m["v"].replace(",", "")) * scale
    if m["hi"]:
        high = Decimal(m["hi"].replace(",", "")) * scale
        if op not in (None, "介于") or suffix not in (None, "之间") or value > high:
            return None
        return value <= target <= high
    if op and suffix:
        return None
    op = op or suffix
    if op in ("不超过", "不高于", "至多", "以下", "<=", "≤"):
        return target <= value
    if op in ("不少于", "不低于", "至少", "以上", ">=", "≥"):
        return target >= value
    if op in ("超过", "高于", "大于", ">"):
        return target > value
    if op in ("不足", "低于", "小于", "<"):
        return target < value
    if op:
        return None
    return abs(value - target) <= (Decimal("0.0051") if unit == "%" else Decimal("0.01"))


def calculation_feedback(document, panel, *, warnings=None):
    groups = panel.get("quote_calculations", [])
    if len(groups) != 1 or len(groups[0].get("pairwise", [])) != 1:
        return []
    group = groups[0]
    gap = Decimal(group["pairwise"][0]["gap_yuan"])
    budgets = group.get("budget_comparisons", [])
    aliases = {}
    for row in budgets:
        name = row["bidder"]
        stem = re.sub(r"^.*?(?:市|县|区)", "", name)
        brand = re.sub(r"(?:物业|保安|科技|医疗|环境|建设|设备).*$", "", stem)
        for alias in {name, stem, brand}:
            if len(alias) >= 2:
                aliases.setdefault(alias, set()).add(name)
    errors = []

    def names(text):
        full = {r["bidder"] for r in budgets if len(r["bidder"]) >= 2 and r["bidder"] in text}
        for name in sorted(full, key=len, reverse=True):
            text = text.replace(name, "")
        return full.union(*(owners for alias, owners in aliases.items() if alias in text))

    def warn(claim):
        msg = f"报价表述需人工确认主体、单位或近似范围：{claim[:100]}"
        if warnings is not None and msg not in warnings:
            warnings.append(msg)

    def check(label, m, owners, *, header_unit=None, collective=False):
        claim = m[0] if m[0].startswith(label) else label + m[0]
        units = {u.replace("％", "%") for u in (m["unit"], m["u2"], header_unit) if u}
        if len(units) != 1:
            return warn(claim)
        unit = units.pop()
        if "预算" in label:
            field = "gap_percent" if label == "距预算比例" else "difference_yuan" if label.startswith("距") else "budget_ratio_percent"
            if (unit == "%") != (field.endswith("percent")):
                return warn(claim)
            if len(owners) != 1 and not (collective and len(owners) == 2 and len({r["budget_yuan"] for r in budgets}) == 1):
                return warn(claim)
            rows = [r for r in budgets if r["bidder"] in owners]
            if len(rows) != len(owners) or any(r.get(field) is None for r in rows):
                return warn(claim)
            targets = [(r["bidder"], Decimal(r[field])) for r in rows]
        elif unit != "%":
            targets = [("两家总价差", gap)]
        else:
            return warn(claim)
        for owner, target in targets:
            ok = _compare(target, m, unit)
            if ok is None:
                warn(claim)
            elif not ok:
                errors.append(f"{owner}的已登记值为{target}{'%' if unit == '%' else '元'}，与报告“{claim}”不符，请核对原件、单位与口径。")

    def prose(text, owners=None):
        for sentence in re.split(r"[。；;！？\n]", text):
            scope = set(owners or ())
            for clause in re.split(r"，|(?<!\d),|,(?!\d)", sentence):
                local = names(clause)
                if local:
                    scope = local
                elif re.search(r"另一家|另一个|另一方|其余|后者|前者|对方", clause):
                    scope = set()
                for m in _CLAIM.finditer(clause):
                    label = m["label"]
                    if label in ("差额", "相差") and not re.search(r"两家.{0,50}总(?:价|报价|额)", clause[: m.start()]):
                        continue
                    prefix = clause[: m.start()]
                    if re.search(r"(?:约|大约|接近|分别|预计|不超过|不少于)$", prefix.strip()) or re.match(r"\s*(?:以上|以下|左右|上下|至|到|[~～—-])", clause[m.end() :]):
                        warn(m[0])
                        continue
                    collective = "均" in clause or "都" in clause
                    bound = names(prefix) or (scope if not local else set())
                    if collective and "两家" in clause and not bound:
                        bound = {r["bidder"] for r in budgets}
                    check(label, m, bound, collective=collective)
            if len(budgets) == 2 and len({r["budget_yuan"] for r in budgets}) == 1:
                m = re.search(r"(?:贴差|距预算比例)(?:分别)?[为：:\s]*(\d+(?:\.\d+)?)%[、，,和及与\s]+(\d+(?:\.\d+)?)%(?!以上|以下|左右)", sentence)
                if m:
                    actual = sorted(Decimal(m[i]) for i in (1, 2))
                    target = sorted(Decimal(r["gap_percent"]) for r in budgets)
                    if any(abs(a - b) > Decimal("0.0051") for a, b in zip(actual, target)):
                        errors.append("报告两家预算贴差比例与工具计算不符，确定值为" + "、".join(str(x) + "%" for x in target) + "。")

    soup = BeautifulSoup(document, "html.parser")
    for tag in soup(["style", "script"]):
        tag.decompose()
    for table in [t for t in soup.find_all("table") if not t.find_parent("table")]:
        try:
            if table.find("table"):
                raise ValueError("nested table")
            grid = table_grid(table)
            if len({len(row) for row in grid}) > 1:
                raise ValueError("ragged table")
        except (ValueError, TypeError):
            warn(table.get_text(" ", strip=True))
            table.replace_with("\n")
            continue
        columns = {}
        headers = {}
        for tr, row in zip(table.find_all("tr"), grid):
            if any(int(cell.get("colspan", 1)) > 1 and re.search(r"\d", cell.get_text()) for cell in tr.find_all(["td", "th"])):
                warn(tr.get_text(" ", strip=True))
                continue
            row_names = set().union(*(names(cell) for cell in row))
            labels = {i: m for i, cell in enumerate(row) if (m := _HEADER.fullmatch(re.sub(r"\s+", "", cell)))}
            numeric = any(re.fullmatch(_VALUE, cell.strip()) or _CLAIM.search(cell) for cell in row)
            if row_names and not numeric and not labels:
                columns = {i: names(cell) for i, cell in enumerate(row)}
                headers = {}
                continue
            for i, cell in enumerate(row):
                if i in labels or names(cell):
                    if _CLAIM.search(cell):
                        prose(cell)
                    continue
                owners = row_names if len(row_names) == 1 else columns.get(i, set())
                if len(row_names) > 1 or (owners and columns.get(i) and owners != columns[i]):
                    owners = set()
                if _CLAIM.search(cell):
                    prose(cell, owners)
                    continue
                value = re.fullmatch(_VALUE, cell.strip())
                if not value:
                    continue
                header = next(iter(labels.values())) if len(labels) == 1 else headers.get(i)
                if header and header["label"] not in ("差额", "相差"):
                    check(header["label"], value, owners, header_unit=header["unit"])
            if labels and not numeric:
                headers = labels
        table.replace_with("\n")
    for tag in soup.find_all(["p", "li", "div", "br", "h1", "h2", "h3", "h4"]):
        tag.insert_before("\n")
        tag.insert_after("\n")
    prose(soup.get_text(" "))
    return list(dict.fromkeys(errors))
