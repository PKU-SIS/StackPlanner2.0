"""Source-only M06 recall for transformed scans and label-bound certificates."""

import re
import unicodedata
from collections import defaultdict
from itertools import combinations

from PIL import Image, ImageChops, ImageOps

VERSION = "scan-certificate-recall-v2"
FAMILIES = (
    "食品经营许可证",
    "食品生产许可证",
    "营业执照",
    "医疗器械经营许可证",
    "医疗器械生产许可证",
    "医疗器械注册证",
    "建筑业企业资质证书",
    "安全生产许可证",
    "道路运输经营许可证",
)
PERMIT_LABEL = re.compile(
    r"(?:许可证(?:编号|号码|号)?|证书(?:编号|号码)|注册证(?:编号|号码))\s*[:：]\s*([A-Z]{0,6}[0-9][A-Z0-9-]{5,31})(?![A-Z0-9])",
    re.I,
)
CREDIT_LABEL = re.compile(
    r"统一社会信用代码(?:[（(]身份证号码[）)])?\s*[:：]?\s*([A-Z0-9]{18})(?![A-Z0-9])",
    re.I,
)

REPRESENTATIVE_LABEL = re.compile(
    r"法定代表人(?:[（(]负责人[）)])?\s*[:：]?\s*([\u4e00-\u9fff·]{2,16})(?=\s|$)"
)


def holder_fields(units):
    """Two explicit holder fields, never an issuer code or an inferred owner."""
    codes, people = set(), set()
    for block in units:
        text, _ = folded_text(block["text"])
        for match in CREDIT_LABEL.finditer(text):
            if not re.search(
                r"(?:发证机关|登记机关|许可机关|数据来源单位)[^\n]{0,30}$",
                text[: match.start()],
            ):
                codes.add(match[1])
        people.update(match[1] for match in REPRESENTATIVE_LABEL.finditer(text))
    return {
        "holder_credit_code": next(iter(codes)) if len(codes) == 1 else "",
        "holder_representative": next(iter(people)) if len(people) == 1 else "",
    }


def dhash(image, width=16):
    small = image.resize((width + 1, width), Image.Resampling.LANCZOS)
    pixels = list(small.get_flattened_data())
    value = 0
    for y in range(width):
        for x in range(width):
            value = (value << 1) | (
                pixels[y * (width + 1) + x] > pixels[y * (width + 1) + x + 1]
            )
    return f"{value:0{width * width // 4}x}"


def scan_fingerprints(image):
    """Derived previews only: original pixels/hashes and displayed seals stay intact."""
    image = image.convert("RGB")
    image.thumbnail((640, 640), Image.Resampling.LANCZOS)
    red, green, blue = image.split()
    red_mask = ImageChops.multiply(
        ImageChops.multiply(
            ImageChops.subtract(red, green).point(lambda x: 255 if x > 30 else 0),
            ImageChops.subtract(red, blue).point(lambda x: 255 if x > 30 else 0),
        ),
        red.point(lambda x: 255 if x > 110 else 0),
    )
    gray = Image.composite(
        Image.new("RGB", image.size, "white"), image, red_mask
    ).convert("L")
    gray = ImageOps.autocontrast(gray, cutoff=1)
    bounds = gray.point(lambda x: 255 if x < 190 else 0).getbbox()
    if bounds is None:
        return []
    gray = gray.crop(bounds)
    result = []
    for rotation in [0, 90, 180, 270]:
        view = gray.rotate(rotation, expand=True)
        w, h = view.size
        tiles = [
            view.crop(box)
            for box in [
                (0, 0, w // 2, h // 2),
                (w // 2, 0, w, h // 2),
                (0, h // 2, w // 2, h),
                (w // 2, h // 2, w, h),
            ]
        ]
        result.append(
            {
                "rotation_degrees": rotation,
                "aspect_ratio": w / h,
                "dhash256": dhash(view),
                "quadrant_hashes": [dhash(tile, 8) for tile in tiles],
            }
        )
    return result


def scan_match(a, b):
    """Strict approximate recall, not an assertion of the same certificate."""
    aa = a.get("scan_fingerprints", [])
    if not aa:
        return None
    first = aa[0]
    matches = []
    for second in b.get("scan_fingerprints", []):
        if (
            abs(first["aspect_ratio"] - second["aspect_ratio"])
            / max(first["aspect_ratio"], second["aspect_ratio"])
            > 0.12
        ):
            continue
        distance = (
            int(first["dhash256"], 16) ^ int(second["dhash256"], 16)
        ).bit_count()
        quadrants = [
            (int(x, 16) ^ int(y, 16)).bit_count()
            for x, y in zip(
                first["quadrant_hashes"], second["quadrant_hashes"], strict=True
            )
        ]
        if distance <= 12 and sum(d <= 10 for d in quadrants) >= 3:
            matches.append(
                {
                    "normalized_dhash_distance": distance,
                    "fingerprint_bits": 256,
                    "relative_rotation_degrees": second["rotation_degrees"],
                    "quadrant_distances": quadrants,
                }
            )
    return (
        min(matches, key=lambda x: x["normalized_dhash_distance"]) if matches else None
    )


def folded_text(text):
    chars, positions = [], []
    for i, char in enumerate(text):
        value = unicodedata.normalize("NFKC", char).upper()
        chars.extend(value)
        positions.extend([i] * len(value))
    return "".join(chars), positions


def certificate_observations(ctx):
    from .structured_text import blocks

    observations, unresolved = [], []
    for doc in ctx.documents("bid"):
        # A single-page OCR block may omit the heading/owner but retain the label.
        # Keep other literal units on that page as context, without joining digit runs.
        by_page = defaultdict(list)
        for block in blocks(ctx, doc):
            pages = block["physical_pages"]
            if len(pages) == 1:
                by_page[pages[0]].append(block)
            elif any(f in block["text"] for f in FAMILIES) and PERMIT_LABEL.search(
                unicodedata.normalize("NFKC", block["text"]).upper()
            ):
                unresolved.append(
                    {
                        "document_id": doc["id"],
                        "physical_pages": pages,
                        "chunk_ids": block["chunk_ids"],
                        "reason": "Multi-page or unpositioned source cannot establish the actual certificate page; no page guessed.",
                    }
                )
        for page, units in by_page.items():
            text = "\n".join(b["text"] for b in units)
            families = [family for family in FAMILIES if family in text]
            specialized = [f for f in families if f != "营业执照"]
            if len(specialized) == 1:
                family = specialized[0]
            elif families == ["营业执照"]:
                family = "营业执照"
            else:
                continue  # Mixed certificate types need source-specific review.
            pattern = CREDIT_LABEL if family == "营业执照" else PERMIT_LABEL
            seen = set()
            holder = holder_fields(units)
            for block in units:
                folded, positions = folded_text(block["text"])
                for match in pattern.finditer(folded):
                    normalized = match[1]
                    lo, hi = positions[match.start(1)], positions[match.end(1) - 1] + 1
                    raw = block["text"][lo:hi]
                    if normalized in seen:
                        continue
                    seen.add(normalized)
                    # An agency's credit code is not the licence holder's identity.
                    if family == "营业执照" and re.search(
                        r"(?:发证机关|登记机关|许可机关|数据来源单位)[^\n]{0,30}$",
                        block["text"][:lo],
                    ):
                        continue
                    observations.append(
                        {
                            "document_id": doc["id"],
                            "bidder": doc["bidder"],
                            "round": doc["round"],
                            "lot": doc["lot"],
                            "page": page,
                            "certificate_family": family,
                            "raw_identifier": raw,
                            "normalized_identifier": normalized,
                            "source_channel": block["source_channel"],
                            "chunk_ids": block["chunk_ids"],
                            "source_quote": block["raw"],
                            **holder,
                        }
                    )
            # An OCR omission must not hide a page with two explicit holder
            # anchors. This only seeds a page-pair review, never certificate identity.
            if not seen and family != "营业执照" and all(holder.values()):
                observations.append(
                    {
                        "document_id": doc["id"],
                        "bidder": doc["bidder"],
                        "round": doc["round"],
                        "lot": doc["lot"],
                        "page": page,
                        "certificate_family": family,
                        "raw_identifier": "",
                        "normalized_identifier": "",
                        "source_channel": "page_source_units",
                        "chunk_ids": [c for b in units for c in b["chunk_ids"]],
                        "source_quote": "\n".join(b["raw"] for b in units),
                        **holder,
                    }
                )
    return observations, unresolved


def identifier_match(a, b):
    if a == b:
        return "exact_labelled_identifier"
    aa = re.fullmatch(r"([A-Z]{0,6})([0-9]{10,24})", a)
    bb = re.fullmatch(r"([A-Z]{0,6})([0-9]{10,24})", b)
    if not aa or not bb or aa[2] != bb[2]:
        return None
    short, long = sorted([aa[1], bb[1]], key=len)
    if len(long) - len(short) == 1 and long.endswith(short):
        return "numeric_core_possible_prefix_loss"
    return None


def certificate_candidates(ctx, image_records, *, observations=None):
    if observations is None:
        observations, _ = certificate_observations(ctx)
    docs = {d["id"]: d for d in ctx.documents("bid")}
    groups = defaultdict(list)
    for row in observations:
        groups[(row["round"], row["lot"], row["certificate_family"])].append(row)
    findings, seen = [], set()
    for group in groups.values():
        for a, b in combinations(group, 2):
            if a["bidder"] == b["bidder"]:
                continue
            a_id, b_id = a["normalized_identifier"], b["normalized_identifier"]
            match = identifier_match(a_id, b_id) if a_id and b_id else None
            holder_match = (
                not (a_id and b_id)
                and a.get("holder_credit_code")
                and a.get("holder_representative")
                and a["holder_credit_code"] == b.get("holder_credit_code")
                and a["holder_representative"] == b.get("holder_representative")
            )
            if holder_match:
                match = "shared_labelled_holder_fields_permit_number_missing"
            key = tuple(
                sorted([(a["document_id"], a["page"]), (b["document_id"], b["page"])])
            ) + (a["certificate_family"],)
            if match is None or key in seen:
                continue
            seen.add(key)
            findings.append(
                {
                    "kind": "certificate_holder_review_candidate"
                    if holder_match
                    else "certificate_identifier_candidate",
                    **(
                        {
                            k: a[k]
                            for k in ["holder_credit_code", "holder_representative"]
                        }
                        if holder_match
                        else {}
                    ),
                    "certificate_family": a["certificate_family"],
                    "identifier_match": match,
                    "raw_identifiers": [a["raw_identifier"], b["raw_identifier"]],
                    "identifier_sources": [a, b],
                    "visual_confirmation_required": True,
                    "risk_verdict": None,
                    "evidence": [
                        ctx.evidence(
                            docs[r["document_id"]],
                            r["page"],
                            image_name="",
                            extraction="original_pdf_page",
                            certificate_identifier_source=r,
                        )
                        for r in [a, b]
                    ],
                    "review_note": "Labelled certificate identifiers seed original-page comparison, independent of scan rotation/size/seals. If a permit number is missing, two agreeing labelled holder fields only request visual review; they do not establish the same permit. Conflicting visible numbers must not be treated as identity. OCR prefix loss is a hypothesis, not a repaired number. Verify both visible owners, full numbers, certificate type, seals and material provenance. Shared public material or lawful supply relationships may explain reuse; no collusion verdict is computed.",
                }
            )
    return findings
