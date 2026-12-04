"""Optional literal report revisions chosen by the agent, never content inference."""

import hashlib
from pathlib import Path

from langchain_core.tools import StructuredTool

GUIDANCE = (
    "【已写HTML的精确修订能力】首次撰写仍用write_file；已有报告仅需局部文字/格式调整时，优先用revise_html，"
    "由你提供旧文件source_path、本次契约新路径path及replacements=[{old_text,new_text,expected_count}]。"
    "逐字匹配，expected_count为正整数；不匹配时查看实际反馈再修改，不猜写原文，不使用正则。"
    "一次可给多项替换；未改内容、双端引文和局限全部保留，不重抄整页，旧报告保留。"
    "new_text可使用模板既定CSS/脚本引用标记，只展开你明确放在new_text中的标记。新文件路径仍逐字使用本次audit_report_contract.path，成功后返回真实原生阶段协议。"
    "仅修改本次实际受托内容，不自行删除证据或正常解释。工具不推断修改、不自动清理编号、不修复HTML标签或阶段JSON。"
)


def revise_html(outputs, source_path, path, replacements):
    root = Path(outputs).resolve()
    prefix = "/mnt/user-data/outputs/"

    def resolve(value):
        if not isinstance(value, str) or not value.startswith(prefix):
            raise ValueError("Only current output HTML is readable or writable")
        relative = Path(value[len(prefix) :])
        target = (root / relative).resolve()
        if ".." in relative.parts or not target.is_relative_to(root) or target.suffix.lower() != ".html":
            raise ValueError("Invalid current output HTML path")
        return target

    source, target = resolve(source_path), resolve(path)
    if source == target or target.exists():
        raise FileExistsError("Create a new report path; never overwrite an existing version")
    if not isinstance(replacements, list):
        raise ValueError("replacements must be an actual array")
    original_raw = source.read_bytes()
    original = original_raw.decode("utf-8")
    changed = original
    for edit in replacements:
        if not isinstance(edit, dict) or set(edit) - {"old_text", "new_text", "expected_count"}:
            raise ValueError("Use old_text, new_text and optional expected_count only")
        old, new, count = edit.get("old_text"), edit.get("new_text"), edit.get("expected_count", 1)
        if not isinstance(old, str) or not old or not isinstance(new, str) or type(count) is not int or count <= 0:
            raise ValueError("Nonempty literal old_text, string new_text and positive integer expected_count required")
        actual = changed.count(old)
        if actual != count:
            raise ValueError(f"Literal match count {actual} does not equal expected_count {count}; no file was created")
        # Expand only markers explicitly supplied as replacement text.
        from .template_assets import SCRIPT_REF, STYLE_REF, _assets

        if STYLE_REF in new or SCRIPT_REF in new:
            _, style, script = _assets()
            for marker, literal in [(STYLE_REF, style), (SCRIPT_REF, script)]:
                if new.count(marker) > 1:
                    raise ValueError("Keep at most one explicit reference to each approved static asset")
                new = new.replace(marker, literal)
        changed = changed.replace(old, new)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as stream:
        stream.write(changed.encode("utf-8"))
    return {"created": path, "sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "source_sha256": hashlib.sha256(original_raw).hexdigest(), "replacement_count": len(replacements), "all_other_text_unchanged": True}


def build_revision_tool(adapter):
    async def revision(source_path: str, path: str, replacements: list[dict]) -> str:
        arguments = {"source_path": source_path, "path": path, "replacements": replacements}
        return await adapter.recorded("revise_html", arguments, lambda: revise_html(adapter.outputs, source_path, path, replacements))

    return StructuredTool.from_function(coroutine=revision, name="revise_html", description=GUIDANCE)
