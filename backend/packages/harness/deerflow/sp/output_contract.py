"""Validate host-supplied public delivery shapes, without repairing answers."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from jsonschema import Draft202012Validator, SchemaError

ABSTENTION_PREFIX = "Abstain:"
_ABSTENTION_LABEL = re.compile(r"(?:\*\*|__)?abstain(?:\*\*|__)?[:\uff1a](?:\*\*|__)?\s*(.+)", re.IGNORECASE)
_MARKDOWN_FENCE = re.compile(r"(`{3,}|~{3,})(.*)")

# Require a statement about withholding the answer itself, not uncertainty
# about a fact that may coexist with an actual verdict.
_ENGLISH_NON_ANSWER = re.compile(
    r"(?:^|[.!?;]\s+|,\s+(?:so|therefore|thus)\s+)(?:"
    r"no\s+(?:final\s+)?(?:answer|verdict|conclusion)\s+"
    r"(?:is\s+(?:being\s+)?|will\s+be\s+)(?:asserted|submitted|provided|given|returned)\b"
    r"|(?:I|we)\s+(?:explicitly\s+)?(?:"
    r"(?:must\s+)?abstain(?=$|[.!?,;:]|\s+(?:because|given)\b)"
    r"|(?:cannot|can't|won't|don't|"
    r"(?:will|do|am|are)\s+(?:explicitly\s+)?not|"
    r"(?:am|are)\s+unable to|refuse to|decline to)\s+(?:"
    r"answer(?:\s+(?:this|the)\s+(?:question|task))?(?=$|[.!?,;:]|\s+(?:from|because|with(?:out)?|given)\b)"
    r"|(?:giv(?:e|ing)|submit(?:ting)?|provid(?:e|ing)|return(?:ing)?|"
    r"offer(?:ing)?|assert(?:ing)?|render(?:ing)?|reach(?:ing)?)\s+"
    r"(?:(?:(?:a|an|any|the|my|our)\s+)?(?:final\s+)?(?:answer|verdict|conclusion)\b"
    r"|[`\"']?answer\s*:)"
    r")))",
    re.IGNORECASE,
)
# Qualifiers about certainty or a secondary question do not withhold the verdict.
_NON_VERDICT_QUALIFIER = re.compile(
    r"^\s+(?:with\s+(?:(?:absolute|complete|full|total|perfect|sufficient|any)\s+)?"
    r"(?:certainty|confidence|precision|accuracy)\b"
    r"|(?:to|about|regarding)\s+(?:why|how|when|where|whether|who|what)\b)",
    re.IGNORECASE,
)
_CHINESE_NON_ANSWER = re.compile(
    r"(?:^|[\u3002\uff01\uff1f\uff1b\uff0c]\s*)"
    r"(?:\u6211(?:\u4eec)?)?"
    r"(?:\u62d2\u7edd|\u65e0\u6cd5|\u4e0d(?:\u80fd|\u4f1a)?|\u672a\u80fd)"
    r"(?:"
    r"(?:\u4f5c\u7b54|\u56de\u7b54(?:\u672c\u9898|\u8fd9\u4e2a\u95ee\u9898|\u8be5\u95ee\u9898)?)"
    r"(?=$|[\u3002\uff01\uff1f\uff1b\uff0c]|\u56e0\u4e3a)"
    r"|(?:\u63d0\u4ea4|\u7ed9\u51fa|\u63d0\u4f9b|\u4f5c\u51fa)[ \t]*"
    r"(?:\u4efb\u4f55|\u6700\u7ec8)?"
    r"(?:\u7ed3\u8bba|\u5224\u5b9a|\u7b54\u6848|[`\"']?answer\s*:)"
    r")",
    re.IGNORECASE,
)


def _visible_non_answer(text: str) -> str | None:
    fence = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if match := _MARKDOWN_FENCE.fullmatch(line):
            marker, suffix = match.groups()
            if not fence:
                fence = marker
            elif marker.startswith(fence) and not suffix.strip():
                fence = ""
            continue
        if fence or line.startswith((">", '"', "'", "\u201c", "\u2018")):
            continue
        if label := _ABSTENTION_LABEL.fullmatch(line):
            if reason := label[1].strip():
                return reason
        prose = line.strip("*_").replace("\u2019", "'")
        english_refusal = any(not _NON_VERDICT_QUALIFIER.match(prose[match.end() :]) for match in _ENGLISH_NON_ANSWER.finditer(prose))
        if english_refusal or _CHINESE_NON_ANSWER.search(prose):
            return line
    return None


def public_abstention_reason(state: Mapping[str, Any], text: str) -> str | None:
    """Read an opted-in benchmark's terminal non-answer declaration."""
    contract = state.get("sp_task_contract")
    if not isinstance(contract, Mapping) or contract.get("mode") != "benchmark" or contract.get("delivery_mode") != "inline" or contract.get("allow_abstention") is not True:
        return None
    first_line = text.lstrip().partition("\n")[0]
    if first_line.startswith(ABSTENTION_PREFIX) and (reason := first_line.removeprefix(ABSTENTION_PREFIX).strip()):
        return reason
    return _visible_non_answer(text)


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON object key {key!r}")
        value[key] = item
    return value


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-JSON constant {value}")


def _has_external_ref(value: Any) -> bool:
    if isinstance(value, Mapping):
        return any((key in {"$ref", "$dynamicRef"} and isinstance(item, str) and not item.startswith("#")) or _has_external_ref(item) for key, item in value.items())
    return isinstance(value, list) and any(_has_external_ref(item) for item in value)


def output_contract_gaps(state: Mapping[str, Any], text: str | None) -> list[str]:
    """Return format gaps only; an empty valid array is not a proven audit."""
    contract = state.get("sp_task_contract")
    if not isinstance(contract, Mapping) or "output_schema" not in contract:
        return []
    schema = contract["output_schema"]
    mode = contract.get("output_parse_mode", "json")
    if mode not in {"json", "text"} or not isinstance(schema, dict) or _has_external_ref(schema):
        return ["Public output contract is unsupported; use a local JSON schema and explicit json/text parse mode."]
    if text is None:
        return ["Public output contract requires a complete readable delivery; a missing or truncated preview cannot validate it."]
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        return ["Public output contract contains an invalid JSON schema."]
    try:
        value = json.loads(text, object_pairs_hook=_strict_object, parse_constant=_reject_constant) if mode == "json" else text
    except (ValueError, RecursionError) as exc:
        return [f"Public output must be exactly one valid JSON value without fences or explanation: {str(exc)[:220]}"]
    errors = []
    for error in Draft202012Validator(schema).iter_errors(value):
        path = "$" + "".join(f"[{part}]" if isinstance(part, int) else f".{part}" for part in error.absolute_path)
        errors.append(f"Public output schema mismatch at {path}: {error.message[:240]}")
        if len(errors) >= 5:
            break
    return errors
