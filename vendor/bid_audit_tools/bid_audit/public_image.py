"""Near matches explain possible public provenance, never erase third-party evidence."""


def near_source(row, references):
    if not row.get("gray_grid"):
        return None
    sample = bytes.fromhex(row["gray_grid"])
    best = None
    for ref in references:
        if (
            not ref.get("gray_grid")
            or abs(row["width"] * ref["height"] / (row["height"] * ref["width"]) - 1)
            > 0.03
        ):
            continue
        dist = (int(row["dhash"], 16) ^ int(ref["dhash"], 16)).bit_count()
        if dist > 9:
            continue
        other = bytes.fromhex(ref["gray_grid"])
        if len(sample) != len(other):
            continue
        error = sum(abs(x - y) for x, y in zip(sample, other)) / len(sample)
        if error > 6:
            continue
        if best is None or error < best["mean_gray_error"]:
            e = ref["evidence"]
            best = dict(
                document_id=e["document_id"],
                page=e["page"],
                image_name=e.get("image_name"),
                dhash_distance=dist,
                mean_gray_error=round(error, 3),
            )
    return best


def public_images(records, references, findings):
    by_page = {
        (r["evidence"]["document_id"], r["page"], r["image_name"]): r for r in records
    }
    matches = {}
    out = []
    for offset, group in enumerate(findings):
        if group.get("kind") not in {
            "identical_decoded_pixels",
            "perceptual_image_candidate",
            "rotation_normalized_image_candidate",
        }:
            continue
        bidders = set()
        sources = []
        for e in group["evidence"]:
            r = by_page.get((e["document_id"], e["page"], e.get("image_name")))
            if not r:
                continue
            scope = (r["round"], r["lot"])
            key = scope + (r["pixel_sha256"],)
            if key not in matches:
                matches[key] = near_source(r, references.get(scope, []))
            if matches[key]:
                bidders.add(r["bidder"])
                sources.append(
                    dict(
                        bidder=r["bidder"],
                        document_id=e["document_id"],
                        page=e["page"],
                        public_image=matches[key],
                    )
                )
        if (
            len(bidders) >= 2
            and len(
                {
                    (
                        s["public_image"]["document_id"],
                        s["public_image"]["page"],
                        s["public_image"]["image_name"],
                    )
                    for s in sources
                }
            )
            == 1
        ):
            out.append(
                dict(
                    kind="与同一招标或公共图片高度近似", offset=offset, sources=sources
                )
            )
    return out
