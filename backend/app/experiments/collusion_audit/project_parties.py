"""Current tender role fields, with literal provenance; no risk verdicts."""

import hashlib
import re
from pathlib import Path

ROLE_LABEL = r"采购代理机构|招标代理机构|集中采购机构|代理机构|采购人|招标人|采购单位|建设单位"
FIELD = re.compile(r"^\s*(?:[一二三四五六七八九十\d]+[.、．]\s*)?(" + ROLE_LABEL + r")(?:名称|信息)?\s*[:：]\s*(.+?)\s*$")
HEADING = re.compile(r"^\s*(?:[一二三四五六七八九十\d]+[.、．]\s*)?(" + ROLE_LABEL + r")(?:信息|名称)?\s*[:：]?\s*$")
NAME_FIELD = re.compile(r"^\s*名\s*称\s*[:：]\s*(.+?)\s*$")


def clean_name(value):
    value = re.split(r"\s*(?:地址|联系人|联系方式|联系电话|采购代理机构|采购人)\s*[:：]", value)[0].strip(" ：:;；。")
    value = re.sub(r"\s+", "", value)
    if not 2 <= len(value) <= 90 or re.search(r"[_*×]{2,}|[Xx]{2,}|请填写|单位名称|采购人名称|依法|应当|有权|负责|以下简称", value):
        return None
    if not re.search(r"公司|医院|中心|大学|学院|学校|研究院|政府|委员会|集团|[局院厅部]([（(].*[）)])?$", value):
        return None
    return value


def parse_role_pages(document, pages):
    rows = []
    for page in pages:
        pending = None
        pending_quote = ""
        left = 0
        for raw in page.get("text", "").splitlines():
            line = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", raw.strip())
            field = FIELD.match(line)
            heading = HEADING.match(line)
            name = NAME_FIELD.match(line)
            if heading:
                pending = heading[1]
                pending_quote = raw.strip()
                left = 6
                continue
            if field:
                label, value = field[1], field[2]
            elif name and pending and left > 0:
                label, value = pending, name[1]
            else:
                left -= 1
                if re.match(r"^\s*(?:\d+[.、．])?\s*(?:项目|供应商|投标人|采购项目)", line):
                    pending = None
                continue
            value = clean_name(value)
            if not value:
                continue
            role = "procurement_agent" if "代理" in label or "集中采购" in label else "buyer"
            aliases = re.findall(r"[（(]([^()（）]+)[）)]", value)
            base = re.sub(r"[（(][^()（）]+[）)]", "", value)
            names = list(dict.fromkeys([value, base, *[x for x in aliases if clean_name(x)]]))
            rows.append(
                {
                    "role": role,
                    "name": base,
                    "aliases": names,
                    "round": document.get("round", "1"),
                    "lot": document.get("lot", "1"),
                    "document_id": document["id"],
                    "physical_pages": page.get("physical_pages") or [page.get("page")],
                    "source_channel": page.get("source_channel", "original_pdf_text"),
                    "source_quote": raw.strip() if field else pending_quote + "\n" + raw.strip(),
                    "source_label": label,
                    "source_sha256": document.get("expected_sha256"),
                    "risk_verdict": None,
                }
            )
    return rows


def current_party_facts(project, manifest, knowledge=None, max_pages=12):
    root = (Path(project) / manifest.get("data_root", ".")).resolve()
    observations = []
    warnings = []
    scope = []
    for document in manifest.get("documents", []):
        if document.get("role") != "tender":
            continue
        path = (root / document["path"]).resolve()
        if not path.is_relative_to(root):
            raise ValueError("Tender path escaped current project")
        if path.suffix.lower() != ".pdf":
            warnings.append(document["id"] + ": identity extraction requires PDF or ordinary source tools")
            continue

        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if document.get("expected_sha256") and digest != document["expected_sha256"]:
            raise ValueError("Tender source hash changed")
        import pypdfium2 as pdfium

        pages = []
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError:
            warnings.append(document["id"] + ": original PDF role text unavailable; verify with original/OCR tools")
            continue
        try:
            for i in range(min(max_pages, len(pdf))):
                pg = pdf[i]
                tp = pg.get_textpage()
                try:
                    pages.append({"page": i + 1, "text": tp.get_text_range(), "source_channel": "original_pdf_text"})
                finally:
                    tp.close()
                    pg.close()
        finally:
            pdf.close()
        scope.append({"document_id": document["id"], "physical_pages": [x["page"] for x in pages], "source_sha256": digest})
        found = parse_role_pages({**document, "expected_sha256": digest}, pages)
        if knowledge is not None and not any(x["role"] == "buyer" for x in found):
            try:
                ocr = []
                for chunk in knowledge.rows(document["id"]):
                    positions = sorted({int(x[0]) for x in chunk["positions"]})
                    if positions and max(positions) <= max_pages:
                        ocr.append({"physical_pages": positions, "text": chunk["content"], "source_channel": "persistent_MinerU_snapshot"})
                found += parse_role_pages({**document, "expected_sha256": digest}, ocr)
            except (OSError, KeyError, ValueError) as exc:
                warnings.append(document["id"] + ": persisted OCR role fields unavailable: " + type(exc).__name__)
        observations += found
    bidders = []
    for document in manifest.get("documents", []):
        if document.get("role") not in {"bid", "quote_detail", "quote_opening"} or not document.get("bidder"):
            continue
        row = {"role": "bidder", "name": document["bidder"], "round": document.get("round", "1"), "lot": document.get("lot", "1"), "source": "current_clean_manifest"}
        if row not in bidders:
            bidders.append(row)
    unique = []
    for row in observations:
        if row not in unique:
            unique.append(row)
    return {
        "version": "current-party-fields-v1",
        "observations": unique,
        "bidders": bidders,
        "extraction_scope": scope,
        "warnings": warnings,
        "buyer_field_found": any(x["role"] == "buyer" for x in unique),
        "risk_verdict": None,
        "interpretation_boundary": (
            "这些是当前招标原件明确标注的主体角色，不是风险结论。当前采购人、代理机构及其明确别名不能仅因出现在投标正文中就称他方机构或历史项目名；"
            "仍须检查插入位置、语义主体与履约对象。未列出的名称不自动属于外部项目；多名称或轮次冲突须按来源复核。"
        ),
    }
