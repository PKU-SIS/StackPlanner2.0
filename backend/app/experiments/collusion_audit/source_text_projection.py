"""Exact input-only views for calculation JSON/JSONL read back as escaped text."""

import hashlib
import json
import re

STYLES = {
    "unicode-standard": (False, (", ", ": ")),
    "unicode-compact": (False, (",", ":")),
    "ascii-standard": (True, (", ", ": ")),
    "ascii-compact": (True, (",", ":")),
}


def encode_jsonl_text(text):
    parts = []
    for line in text.splitlines(keepends=True):
        leading = line[: len(line) - len(line.lstrip())]
        tail = line[len(leading) :]
        try:
            value, end = json.JSONDecoder().raw_decode(tail)
            literal = tail[:end]
            suffix = tail[end:]
            style = next((name for name, (ascii_mode, separators) in STYLES.items() if json.dumps(value, ensure_ascii=ascii_mode, separators=separators) == literal), None)
            if not isinstance(value, (dict, list)) or suffix.strip() or style is None:
                raise ValueError("Noncanonical source line")
            parts.append({"value": value, "style": style, "prefix": leading, "suffix": suffix})
        except (ValueError, TypeError, StopIteration):
            parts.append({"literal": line})
    view = {"parts": parts}
    if decode_jsonl_text(view) != text:
        raise ValueError("Source roundtrip mismatch")
    return view


def decode_jsonl_text(view):
    result = []
    for part in view["parts"]:
        if "literal" in part:
            result.append(part["literal"])
        else:
            ascii_mode, separators = STYLES[part["style"]]
            result.append(part["prefix"] + json.dumps(part["value"], ensure_ascii=ascii_mode, separators=separators) + part["suffix"])
    return "".join(result)


def encode_json_text(text):
    prefix = text[: len(text) - len(text.lstrip())]
    body = text[len(prefix) :]
    value, end = json.JSONDecoder().raw_decode(body)
    if not isinstance(value, (dict, list)) or body[end:].strip():
        raise ValueError("Not a complete structured JSON source")
    for ascii_mode in (False, True):
        for indent in (None, 2, 4):
            for separators in (None, (",", ":")):
                literal = json.dumps(value, ensure_ascii=ascii_mode, indent=indent, separators=separators, allow_nan=False)
                if literal == body[:end]:
                    view = {"value": value, "style": {"ensure_ascii": ascii_mode, "indent": indent, "separators": separators}, "prefix": prefix, "suffix": body[end:]}
                    if decode_json_text(view) == text:
                        return view
    raise ValueError("Source cannot be restored byte for byte")


def decode_json_text(view):
    return view["prefix"] + json.dumps(view["value"], **view["style"], allow_nan=False) + view["suffix"]


def project_calculation_source_text(value, previous_messages, action_id, tool_call_id):
    from .prompt_references import deduplicate_note

    if not isinstance(value, dict) or value.get("source") != "verified_current_calculation_source":
        return value, {}
    text, path, run = value.get("text"), value.get("file_path"), value.get("audit_run_id")
    if not isinstance(text, str) or len(text) < 2048 or not isinstance(path, str) or not isinstance(run, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", run):
        return value, {}
    if not path.startswith("/mnt/user-data/outputs/bid_audit/" + run + "/") or not path.endswith((".jsonl", ".json")) or any(p in {".", ".."} for p in path.split("/")):
        return value, {}
    try:
        complete_json = path.endswith(".json")
        if complete_json and (value.get("offset") != 0 or value.get("next_offset") is not None or value.get("total_chars") != len(text)):
            return value, {}
        view = encode_json_text(text) if complete_json else encode_jsonl_text(text)
        view_key = "$sp_json_text" if complete_json else "$sp_jsonl_text"
        compact, stats = deduplicate_note(view, previous_messages, action_id, preserve_mapping_order=True)
        if not complete_json and not stats.get("reused_values"):
            return value, {}

        def rebase(item):
            if isinstance(item, dict):
                if set(item) == {"$sp_input_ref"} and item["$sp_input_ref"][0] == "note":
                    return {"$sp_input_ref": ["tool:" + tool_call_id, "/text/" + view_key + item["$sp_input_ref"][1]]}
                return {k: rebase(v) for k, v in item.items()}
            return [rebase(v) for v in item] if isinstance(item, list) else item

        compact = rebase(compact)
        projected = {
            **value,
            "text": {view_key: compact},
            "_input_transport": {
                "kind": "lossless_calculation_json" if complete_json else "lossless_calculation_jsonl",
                "literal_text_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "literal_text_chars": len(text),
                "instruction": (
                    (
                        "text是原完整JSON文件的无损结构化读取视图，value保留全部原始数据，style/prefix/suffix可逐字还原原文件。"
                        if complete_json
                        else "text是原JSONL的无损结构化读取视图；parts中的value是原始完整记录，literal是未解析原文（含截断尾行）。"
                    )
                    + "$sp_input_ref=[task或tool:调用编号,JSON Pointer]仅复用本次输入前面已完整出现的相同值；按原值理解，无须重读。"
                    "每端来源、不同引文、文件偏移和后续读取位置不变。这不是风险结论或模型输出JSON修复。"
                ),
            },
        }
        before, after = len(json.dumps(value, ensure_ascii=False)), len(json.dumps(projected, ensure_ascii=False))
        if after + 1024 >= before:
            return value, {}
        return projected, {**stats, "before_chars": before, "after_chars": after, "source_text_roundtrip": True, "partial_tail_preserved": not complete_json, "source_format": "json" if complete_json else "jsonl"}
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        return value, {}
