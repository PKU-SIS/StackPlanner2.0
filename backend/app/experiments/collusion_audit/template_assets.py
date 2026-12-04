"""Explicit static-asset macros for opt-in local HTML delivery, never prose repair."""

import re

from .html_report import template_text

STYLE_REF = "<!--REVIEW-TEMPLATE-STYLES-->"
SCRIPT_REF = "<!--REVIEW-TEMPLATE-INTERACTIONS-->"
INSTRUCTION = (
    "本机生成配置采用显式静态资源引用，减少重复生成固定CSS和脚本。"
    "layout_template中的" + STYLE_REF + "及" + SCRIPT_REF + "各保留一次，位置不变；"
    "write_file会只将这两个标记替换为已批准模板中逐字相同的内联样式和离线脚本。"
    "不用读取或重写CSS和JavaScript；完整生成其余HTML，包括所有真实意见、证据、反证、局限、表格和来源。"
    "仍创建完整的单个HTML文件；此能力不补齐标签、不改变正文或审核判断、不修复阶段JSON。"
)


def _assets():
    text = template_text()
    styles = re.findall(r"<style\b[^>]*>[\s\S]*?</style>", text, re.I)
    scripts = re.findall(r"<script\b[^>]*>[\s\S]*?</script>", text, re.I)
    if len(styles) != 1 or len(scripts) != 1:
        raise ValueError("Approved reader template must have exactly one style and script block")
    return text, styles[0], scripts[0]


def reference_template():
    text, style, script = _assets()
    return text.replace(style, STYLE_REF, 1).replace(script, SCRIPT_REF, 1)


def expand_assets(content):
    if STYLE_REF not in content and SCRIPT_REF not in content:
        return content
    if content.count(STYLE_REF) != 1 or content.count(SCRIPT_REF) != 1:
        raise ValueError("Keep exactly one reference to each approved template asset")
    _, style, script = _assets()
    return content.replace(STYLE_REF, style, 1).replace(SCRIPT_REF, script, 1)


def compact_approved_assets(content):
    """Lossless input-only view; custom/partial HTML is kept literally."""
    if not isinstance(content, str) or STYLE_REF in content or SCRIPT_REF in content:
        return content
    _, style, script = _assets()
    if content.count(style) != 1 or content.count(script) != 1:
        return content
    compact = content.replace(style, STYLE_REF, 1).replace(script, SCRIPT_REF, 1)
    return compact if expand_assets(compact) == content else content
