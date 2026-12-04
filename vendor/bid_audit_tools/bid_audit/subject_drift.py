"""Source-addressed self-reference changes within numbered prose, never a verdict.

This adds local editing candidates; existing M07 collections stay untouched.
Equivalent first-person names alone do not establish an error or collusion.
"""

import re
from bisect import bisect_right
from difflib import SequenceMatcher

from .punctuation_sources import VisibleUnits
from .structured_text import blocks, evidence

SELF = r"我单位|本单位|本公司|我公司|本企业|我企业|本投标人|我方|我司"
ITEM = re.compile(
    r"(?<![\d.．])(?P<number>[0-9０-９]{1,2})\s*[.．、)）]\s*(?P<subject>" + SELF + r")"
)
SPACE = re.compile(r"\s+")


def visible(block):
    raw = block.get("raw", block["text"])
    if re.search(r"</?(?:p|div|table|tr|td|th|b|span|br|li)\b", raw, re.I):
        parser = VisibleUnits()
        parser.feed(raw)
        parser.flush()
        return "\n".join(parser.units)
    return block["text"]


def semantic(text):
    return re.sub(r"[^\w\u4e00-\u9fff]", "", re.sub(SELF, "自身", SPACE.sub("", text)))


def equivalent(a, b):
    return (a == b and len(a) >= 4) or (
        len(a) >= 8
        and len(b) >= 8
        and SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.9
    )


def trajectories(ctx, doc):
    by_channel = {}
    for block in blocks(ctx, doc):
        by_channel.setdefault(block["source_channel"], []).append(block)
    result = []
    for channel, units in by_channel.items():
        # Keep source order and explicit unit boundaries; never insert punctuation.
        offsets, pieces, cursor = [], [], 0
        for block in units:
            text = visible(block)
            offsets.append(cursor)
            pieces.append(text)
            cursor += len(text) + 1
        text = "\n".join(pieces)
        matches = list(ITEM.finditer(text))
        entries = []
        for i, match in enumerate(matches):
            stop = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[match.start() : stop]
            # Page footers after a completed clause are not part of that clause.
            end = re.search(r"[。；;](?=\s*(?:\n|$))", body)
            if end:
                body = body[: end.end()]
            body = body.strip()
            block_index = max(0, bisect_right(offsets, match.start()) - 1)
            last = max(
                block_index, bisect_right(offsets, match.start() + len(body) - 1) - 1
            )
            used = units[block_index : last + 1]
            own = dict(units[block_index])
            own["physical_pages"] = sorted(
                {p for b in used for p in b["physical_pages"]}
            )
            own["page"] = (
                own["physical_pages"][0] if len(own["physical_pages"]) == 1 else None
            )
            own["chunk_ids"] = list(
                dict.fromkeys(c for b in used for c in b["chunk_ids"])
            )
            own["positions"] = [p for b in used for p in b["positions"]]
            terminal = re.search(r"[。；;！？!?]$", body)
            entries.append(
                {
                    "number": int(match["number"]),
                    "subject": match["subject"],
                    "body": body,
                    "terminal": terminal[0] if terminal else None,
                    "start": match.start(),
                    "block": own,
                    "signature": semantic(body[match.end() - match.start() :]),
                }
            )
        for i in range(1, len(entries) - 1):
            prev, focal, following = entries[i - 1 : i + 2]
            if not (prev["number"] + 1 == focal["number"] == following["number"] - 1):
                continue
            if (
                max(focal["start"] - prev["start"], following["start"] - focal["start"])
                > 6000
            ):
                continue
            if (
                prev["subject"] != following["subject"]
                or prev["subject"] == focal["subject"]
            ):
                continue
            triple = [prev, focal, following]
            result.append(
                {"channel": channel, "entries": triple, "signature": focal["signature"]}
            )
    return result


def audit(ctx):
    references = [
        (d, t)
        for d in ctx.documents("tender", "public_template")
        for t in trajectories(ctx, d)
    ]
    rows = []
    for doc in ctx.documents("bid"):
        for trajectory in trajectories(ctx, doc):
            triple = trajectory["entries"]
            prev, focal, following = triple
            # Text and OCR evidence corroborate one observation rather than two risks.
            # OCR chunks can span a wider page range; compare quote and overlapping pages.
            existing = next(
                (
                    r
                    for r in rows
                    if r["document_id"] == doc["id"]
                    and r["signature"] == trajectory["signature"]
                    and r["subject_transition"] == [e["subject"] for e in triple]
                    and r["terminal_transition"] == [e["terminal"] for e in triple]
                    and (
                        set(r["physical_pages"]) & set(focal["block"]["physical_pages"])
                    )
                ),
                None,
            )
            ev = [
                evidence(
                    ctx,
                    doc,
                    e["block"],
                    e["body"],
                    local_item_number=e["number"],
                    self_reference=e["subject"],
                    terminal_punctuation=e["terminal"],
                )
                for e in triple
            ]
            if existing is not None:
                existing["evidence"].extend(
                    e for e in ev if e not in existing["evidence"]
                )
                existing["source_channels"] = sorted(
                    set(existing["source_channels"]) | {trajectory["channel"]}
                )
                continue
            source_matches = []
            for ref, rt in references:
                if (str(ref.get("round", "")), str(ref.get("lot", ""))) != (
                    str(doc.get("round", "")),
                    str(doc.get("lot", "")),
                ):
                    continue
                if [e["subject"] for e in rt["entries"]] != [
                    e["subject"] for e in triple
                ]:
                    continue
                if [e["terminal"] for e in rt["entries"]] != [
                    e["terminal"] for e in triple
                ]:
                    continue
                if not all(
                    equivalent(a["signature"], b["signature"])
                    for a, b in zip(triple, rt["entries"])
                ):
                    continue
                source_matches.append(
                    {
                        "document_id": ref["id"],
                        "evidence": [
                            evidence(ctx, ref, e["block"], e["body"])
                            for e in rt["entries"]
                        ],
                    }
                )
            row = {
                "kind": "local_self_reference_drift_for_review",
                "document_id": doc["id"],
                "bidder": doc["bidder"],
                "round": doc.get("round"),
                "lot": doc.get("lot"),
                "item_numbers": [e["number"] for e in triple],
                "subject_transition": [e["subject"] for e in triple],
                "terminal_transition": [e["terminal"] for e in triple],
                "coupled_terminal_drift": prev["terminal"] is not None
                and prev["terminal"] == following["terminal"]
                and focal["terminal"] is not None
                and focal["terminal"] != prev["terminal"],
                "focal_clause": focal["body"],
                "neighbor_clauses": [prev["body"], following["body"]],
                "physical_pages": focal["block"]["physical_pages"],
                "source_channels": [trajectory["channel"]],
                "signature": trajectory["signature"],
                "reference_status": "matched_local_reference"
                if source_matches
                else "no_matching_local_reference",
                "reference_matches": source_matches,
                "interpretation": "Self-reference variants can denote the same entity. Review the local inconsistency, source template, OCR/original page and cross-bid alignment; absence of a local source match is not proof of a private source or collusion.",
                "evidence": ev,
            }
            rows.append(row)
    groups = []
    for row in rows:
        group = next(
            (
                g
                for g in groups
                if (g[0]["round"], g[0]["lot"]) == (row["round"], row["lot"])
                and g[0]["subject_transition"] == row["subject_transition"]
                and g[0]["terminal_transition"] == row["terminal_transition"]
                and equivalent(g[0]["signature"], row["signature"])
            ),
            None,
        )
        if group is None:
            groups.append([row])
        else:
            group.append(row)
    findings = []
    for group in groups:
        bidders = sorted({r["bidder"] for r in group})
        if len(bidders) < 2:
            continue
        findings.append(
            {
                "kind": "shared_local_self_reference_drift_for_review",
                "bidder_count": len(bidders),
                "bidders": bidders,
                "document_ids": sorted({r["document_id"] for r in group}),
                "subject_transition": group[0]["subject_transition"],
                "terminal_transition": group[0]["terminal_transition"],
                "coupled_terminal_drift": group[0]["coupled_terminal_drift"],
                "source_origin_status": "matched_local_reference"
                if all(r["reference_matches"] for r in group)
                else "local_reference_not_verified_for_all",
                "risk_verdict": None,
                "contexts": [
                    {k: v for k, v in r.items() if k != "evidence"} for r in group
                ],
                "evidence": [e for r in group for e in r["evidence"]],
            }
        )
    return {
        "subject_drift_findings": findings,
        "subject_drift_observations": rows,
        "subject_drift_metrics": {
            "observations": len(rows),
            "shared_groups": len(findings),
            "detector_scope": "Numbered prose with consecutive self-reference A-B-A context; includes adjacent-page source text and OCR. Unnumbered paragraphs and changes without an observable return remain outside this detector.",
            "automatic_risk_verdict": False,
        },
    }
