"""Small deterministic feedback for explicit quoted calculation claims, not prose repair."""

import re
from decimal import Decimal

from bs4 import BeautifulSoup


def calculation_feedback(document, panel):
    groups = panel.get("quote_calculations", [])
    if len(groups) != 1:
        return []
    group = groups[0]
    pairs = group.get("pairwise", [])
    if len(pairs) != 1:
        return []
    soup = BeautifulSoup(document, "html.parser")
    for tag in soup(["style", "script"]):
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    errors = []
    expected = Decimal(pairs[0]["gap_yuan"])
    pattern = r"(?:总价|总额|总报价)(?:相差|差额|差距|差)[^\d。；]{0,12}([\d,]+(?:\.\d+)?)\s*(万元|元)"
    pattern2 = r"(?:差额|相差)[^\d。；]{0,8}([\d,]+(?:\.\d+)?)\s*(万元|元)"
    spans = []
    for p in [pattern, pattern2]:
        for m in re.finditer(p, text):
            before = text[max(0, m.start() - 150) : m.start()]
            if p == pattern2 and not re.search(r"两家.{0,50}(?:总价|总报价|总额)", before):
                continue
            if m.span() in spans:
                continue
            spans.append(m.span())
            v = Decimal(m[1].replace(",", "")) * (10000 if m[2] == "万元" else 1)
            if abs(v - expected) > Decimal("0.01"):
                errors.append(f"已登记两家总价差为{expected:.2f}元；报告“{m[0]}”与确定性计算不符，请据原件金额复核，不自动改写。")
    budgets = list({(r["bidder"], r["budget_yuan"]): r for r in group.get("budget_comparisons", [])}.values())
    aliases = {}
    for row in budgets:
        name = row["bidder"]
        stem = re.sub(r"^.*?(?:市|县|区)", "", name)
        brand = re.sub(r"(?:物业|保安|科技|医疗|环境|建设|设备).*$", "", stem)
        for alias in {name, stem, brand}:
            if len(alias) >= 2:
                aliases.setdefault(alias, set()).add(name)
    checks = [(r"距预算(?:金额)?[为约：:\s]*([\d,]+(?:\.\d+)?)\s*(万元|元)", "difference_yuan"), (r"(?:占预算|为预算的|预算的)[约为：:\s]*([\d,]+(?:\.\d+)?)\s*(%)", "budget_ratio_percent")]
    for expression, field in checks:
        for match in re.finditer(expression, text):
            before = text[max(0, match.start() - 180) : match.start()]
            mentions = [(m.end(), next(iter(names))) for alias, names in aliases.items() if len(names) == 1 for m in re.finditer(re.escape(alias), before)]
            if not mentions:
                continue
            owner = max(mentions)[1]
            rows = [r for r in budgets if r["bidder"] == owner]
            if len(rows) != 1:
                continue
            actual = Decimal(match[1].replace(",", "")) * (10000 if match[2] == "万元" else 1)
            target = Decimal(rows[0][field])
            tolerance = Decimal("0.0051") if field.endswith("percent") else Decimal("0.01")
            if abs(actual - target) > tolerance:
                errors.append(f"{owner}的已登记{field}为{target}；报告‘{match[0]}’不符，请核对单位与口径后自行修订。")
    if len(budgets) == 2 and len({r["budget_yuan"] for r in budgets}) == 1:
        m = re.search(r"(?:贴差|距预算比例)(?:分别)?[^\d。；]{0,8}(\d+(?:\.\d+)?)%[、，,和及与\s]+(\d+(?:\.\d+)?)%", text)
        if m:
            actual = sorted(Decimal(m[i]) for i in [1, 2])
            target = sorted(Decimal(r["gap_percent"]) for r in budgets)
            if any(abs(a - b) > Decimal("0.0051") for a, b in zip(actual, target)):
                errors.append("报告两家预算贴差比例与工具计算不符；确定值为" + "、".join(str(x) + "%" for x in target) + "。请确认口径后自行修订，宿主不修改原文。")
    return list(dict.fromkeys(errors))
