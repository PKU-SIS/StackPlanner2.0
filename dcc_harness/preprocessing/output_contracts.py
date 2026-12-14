"""Recognize published source/output contracts from public instructions only."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from string import Template

from dcc_harness.data import PublicTask

# Accept a standalone final verdict, not an answer template quoted in prose.
# Earlier analysis may not contain a competing Answer marker.
_NBA_FINAL_VERDICT_PATTERN = (
    r"^(?:(?:(?![Aa][Nn][Ss][Ww][Ee][Rr][ \t]*:)[^\r\n])*\r?\n)*"
    r"Answer: (?:False\.|True\. Illegal Operation: [A-Z]\. Problematic Team: [A-Z]\.)\s*$"
)


@lru_cache(maxsize=1)
def _published_formats() -> tuple[tuple[str, dict], ...]:
    root = Path(__file__).resolve().parents[2] / "configs/dcc/prompts/finauditing"
    schemas = {
        "finre": {
            "output_parse_mode": "text",
            "output_schema": {
                "type": "string",
                "enum": ["Reversal", "Inappropriateness", "CombinationErr"],
            },
        },
        "finsm": {
            "output_parse_mode": "json",
            "output_schema": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
            },
        },
        "finmr": {
            "output_parse_mode": "json",
            "output_schema": {
                "type": "object",
                "required": ["extracted_value", "calculated_value"],
                "additionalProperties": False,
                "properties": {
                    key: {"type": "string", "minLength": 1}
                    for key in ("extracted_value", "calculated_value")
                },
            },
        },
    }
    return tuple(
        ((root / f"{name}.md").read_text().strip(), contract)
        for name, contract in schemas.items()
    )


@lru_cache(maxsize=1)
def _published_nba_parts() -> tuple[str, str, str]:
    path = (
        Path(__file__).resolve().parents[2]
        / "configs/dcc/prompts/rulearena-nba/task.md"
    )
    # Match the public rendered prompt, including string.Template's $$ -> $
    # monetary-dollar escaping. Substitution values are not expanded again.
    rendered = Template(path.read_text().strip()).substitute(
        rules="${rules}", document_text="${document_text}"
    )
    before_rules, remainder = rendered.split("${rules}", 1)
    between, after_scenario = remainder.split("${document_text}", 1)
    return before_rules, between, after_scenario


def _has_public_nba_instructions(body: str) -> bool:
    remaining = body
    for part in _published_nba_parts():
        position = remaining.find(part)
        if position < 0:
            return False
        remaining = remaining[position + len(part) :]
    return True


def _nba_schema(task: PublicTask) -> dict:
    schema = {"type": "string", "pattern": _NBA_FINAL_VERDICT_PATTERN}
    # Only bind labels from the scenario rendered in the published template.
    _, before, after = _published_nba_parts()
    if task.benchmark != "dcc_inline" or not task.document or before + task.document + after not in task.prompt:
        return schema
    sections = re.split(r"(?m)^Operations:[ \t]*\r?$", task.document)
    if len(sections) != 2:
        return schema
    labels = []
    for line in sections[1].splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([A-Z])\.[ \t]+\S.*", line)
        if not match or match[1] in labels:
            return schema
        labels.append(match[1])
    if labels:
        schema["pattern"] = _NBA_FINAL_VERDICT_PATTERN.replace(
            "Illegal Operation: [A-Z]", f"Illegal Operation: [{''.join(labels)}]"
        )
        schema["description"] = (
            f"For a violation, use one operation from this scenario ({', '.join(labels)}). "
            "Verify the responsible team against the transaction and the rules."
        )
    return schema


def _source_file(name: str, text: str, read_max_chars: int) -> dict:
    lines = text.splitlines()
    source = {"path": f"/mnt/user-data/uploads/{name}", "total_lines": len(lines)}
    if read_max_chars <= 0 or len(text) <= read_max_chars:
        return source

    # Native ranged reads join lines with one newline. Only send split points.
    breaks = []
    size = 0
    for index, line in enumerate(lines):
        if index and size + 1 + len(line) > read_max_chars:
            breaks.append(index)
            size = len(line)
        else:
            size += len(line) + int(index > 0)
    if breaks:
        source["prefetch_breaks"] = breaks
    return source


def public_output_contract(task: PublicTask, *, read_max_chars: int = 50_000) -> dict:
    if task.benchmark == "clause":
        return {
            "delivery_mode": "artifact",
            "output_file_extension": ".json",
            "output_parse_mode": "json",
            "output_schema": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["text", "explanation"],
                    "additionalProperties": False,
                    "properties": {
                        "text": {"type": "string", "pattern": r"\S"},
                        "explanation": {"type": "string"},
                    },
                },
            },
            "source_requirements": {
                "audit_agent": "reporter",
                "skill_names": ["clause"],
                "document_ids": [],
                "files": [
                    {
                        "path": f"/mnt/user-data/uploads/{item.name}",
                        "total_lines": len(item.text.splitlines()),
                    }
                    for item in task.files
                ],
            },
        }
    if task.benchmark not in {"dcc", "dcc_files", "dcc_inline"}:
        return {}
    bodies = [task.prompt, *(item.text for item in task.files)]
    matches = [
        contract
        for published, contract in _published_formats()
        if any(published in body for body in bodies)
    ]
    if len(matches) > 1:
        raise ValueError("conflicting published public output contracts")
    # Return independent state, never expose a mutable shared template.
    import copy

    nba = any(_has_public_nba_instructions(body) for body in bodies)
    if matches and nba:
        raise ValueError("conflicting published public output contracts")
    if not matches and not nba:
        return {}
    contract = (
        copy.deepcopy(matches[0])
        if matches
        else {
            "allow_abstention": True,
            "output_parse_mode": "text",
            "output_schema": _nba_schema(task),
        }
    )
    contract["delivery_mode"] = "inline"
    context = next(
        (
            json.loads(item.text)
            for item in task.files
            if item.name == "dcc-context.json"
        ),
        {},
    )
    contract["source_requirements"] = {
        "audit_agent": "researcher",
        "files": [
            _source_file(item.name, item.text, read_max_chars if nba else 0)
            for item in task.files
        ],
        "document_ids": context.get("retrieval", {}).get("document_ids", []),
    }
    contract["output_file_extension"] = (
        ".json" if contract["output_parse_mode"] == "json" else ".txt"
    )
    return contract
