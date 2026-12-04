"""Conservative numbered quotation continuation and exact printed-unit sums."""

import re
from decimal import Decimal


def _column(header, names):
    hits = [i for i, cell in enumerate(header) if re.sub(r"\s+", "", cell) in names]
    return hits[0] if len(hits) == 1 else None


def _ordinal(row, index):
    if index is None or index >= len(row):
        return None
    value = row[index].strip()
    return int(value) if re.fullmatch(r"[1-9]\d{0,4}", value) else None


def _number(value):
    value = re.sub(r"\s+", "", value).replace("，", ",")
    if not re.fullmatch(r"(?:人民币)?[￥¥]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:元)?", value):
        return None
    return Decimal(re.sub(r"人民币|[￥¥,元]", "", value))


def _is_total(row):
    return any(re.sub(r"\s+", "", cell) in {"合计", "总计", "总金额", "报价合计"} for cell in row)


def amount_arithmetic(observation):
    header, rows = observation["header"], observation["rows"]
    index = _column(header, {"序号", "编号"})
    amount = _column(header, {"总价", "总价(元)", "总价（元）", "含税小计(元)", "含税小计（元）"})
    if amount is None:
        amount = _column(header, {"金额", "金额(元)", "金额（元）"})
    if amount is None:
        return None
    items = [r for r in rows if _ordinal(r, index) is not None]
    orders = [_ordinal(r, index) for r in items]
    values = [_number(r[amount]) if amount < len(r) else None for r in items]
    totals = [_number(r[amount]) for r in rows if _is_total(r) and amount < len(r)]
    readable = bool(items) and all(v is not None for v in values)
    subtotal = sum(values, Decimal(0)) if readable else None
    total = totals[0] if len(totals) == 1 else None
    contiguous = bool(orders) and orders == list(range(1, len(orders) + 1))
    complete = readable and contiguous and total is not None
    return {
        "item_count": len(items),
        "computed_row_sum": f"{subtotal:.2f}" if subtotal is not None else None,
        "printed_total": f"{total:.2f}" if total is not None else None,
        "difference": f"{subtotal - total:.2f}" if complete else None,
        "numbered_rows_contiguous": contiguous,
        "all_amount_cells_readable": readable,
        "printed_total_present": total is not None,
        "continuation_check_required": not complete,
        "unit": "原表金额单位；币种、含税及本次采购归属仍须核验",
        "formula": "sum(已读取编号行的原表总价列); difference=sum-原表合计",
        "risk_verdict": None,
        "note": "只有已读行的精确计算，不证明所有行或整个项目已覆盖。没有合计或编号不连续时须核续页，不能将本页行和与投标总价的差额直接称为漏项。",
    }


def extend_numbered_quotation(observation, grid, pages):
    """Merge only consecutive numbered rows on the same/next physical page."""
    if observation is None or observation["table_kind"] != "quotation_items":
        return False
    old_pages = observation.get("source_pages", [])
    if not old_pages or not pages or not 0 <= min(pages) - max(old_pages) <= 1:
        return False
    if any(_is_total(row) for row in observation["rows"]):
        return False
    width = len(observation["header"])
    if not grid or any(len(row) != width for row in grid):
        return False
    index = _column(observation["header"], {"序号", "编号"})
    old = [_ordinal(row, index) for row in observation["rows"]]
    new = [_ordinal(row, index) for row in grid if not _is_total(row)]
    if not old or any(v is None for v in old + new) or not new:
        return False
    if old != list(range(old[0], old[0] + len(old))) or new != list(range(old[-1] + 1, old[-1] + 1 + len(new))):
        return False
    observation["rows"].extend([list(row) for row in grid])
    observation["source_pages"] = sorted(set(old_pages + pages))
    observation["continuation_basis"] = "相邻物理页、列宽一致、明确序号连续；原页和每段原文证据均保留，归属仍须复核"
    return True
