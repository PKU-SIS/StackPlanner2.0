"""Explicit split-bid staging: merged reading view and immutable forensic originals."""

import argparse
import hashlib
import json
import tempfile
from contextlib import closing
from pathlib import Path

from .knowledge import atomic
from .operator import SAFE_ID, file_hash, read_json, stage_manifest

VERSION = "split-bids-v1"
ORIGINAL_RULES = frozenset({"M10", "M11", "M12"})


def rule_manifest_path(project, rule_id):
    project = Path(project).resolve()
    path = project / "manifest.json"
    if not path.is_file():
        return path  # Preserve the underlying calculator error contract.
    info = read_json(path).get("preprocessing", {})
    if not info or rule_id not in ORIGINAL_RULES:
        return path
    if info.get("version") != VERSION:
        raise ValueError("Unknown preprocessing version")
    selected = (project / info["original_manifest"]).resolve()
    if not selected.is_relative_to(project) or not selected.is_file():
        raise ValueError("Original manifest escaped project or is missing")
    if file_hash(selected) != info["original_manifest_sha256"]:
        raise ValueError("Original manifest hash changed")
    return selected


def source_locations(document, page):
    if type(page) is not int:
        return []
    return [
        {"document_id": part["id"], "path": part["path"], "sha256": part["expected_sha256"], "label": part["label"], "page": page - part["merged_page_start"] + 1}
        for part in document.get("source_parts", [])
        if part["merged_page_start"] <= page <= part["merged_page_end"]
    ]


def validate_split_project(project):
    project = Path(project).resolve()
    manifest = read_json(project / "manifest.json")
    info = manifest.get("preprocessing")
    if not info:
        return {"merged_bidders": 0}
    originals = read_json(rule_manifest_path(project, "M10"))
    by_id = {doc["id"]: doc for doc in originals["documents"]}
    for doc in manifest["documents"] + originals["documents"]:
        path = (project / doc["path"]).resolve()
        if not path.is_relative_to(project) or not path.is_file() or file_hash(path) != doc["expected_sha256"]:
            raise ValueError("Source SHA256 mismatch: " + doc["id"])
    merged = 0
    for doc in manifest["documents"]:
        if not doc.get("source_parts"):
            continue
        merged += 1
        cursor = 1
        for part in doc["source_parts"]:
            original = by_id[part["id"]]
            if any(original.get(k) != doc.get(k) for k in ["bidder", "round", "lot", "role"]):
                raise ValueError("Split part identity differs from parent")
            if original["expected_sha256"] != part["expected_sha256"] or original["path"] != part["path"]:
                raise ValueError("Split part provenance mismatch")
            if part["merged_page_start"] != cursor or part["merged_page_end"] - cursor + 1 != original["original_pages"]:
                raise ValueError("Non-contiguous split page mapping")
            cursor = part["merged_page_end"] + 1
        if cursor - 1 != doc["original_pages"]:
            raise ValueError("Merged page mapping incomplete")
        mapping_path = (project / doc["page_map"]).resolve()
        if not mapping_path.is_relative_to(project):
            raise ValueError("Page map escaped project")
        mapping = read_json(mapping_path)
        if mapping["source_parts"] != doc["source_parts"] or mapping["merged_sha256"] != doc["expected_sha256"]:
            raise ValueError("Page-map content differs from manifest")
    return {"merged_bidders": merged, "reading_documents": len(manifest["documents"]), "original_documents": len(originals["documents"])}


def prepare_split_bids(specification, workspace):
    """Parts are explicitly ordered by the operator, never by opaque filenames."""
    import pypdfium2 as pdfium

    specification, workspace = Path(specification).resolve(), Path(workspace).resolve()
    spec = read_json(specification)
    if workspace.exists() or set(spec) != {"project_id", "project_name", "documents"}:
        raise ValueError("Choose a new workspace and an explicit clean input specification")
    scopes = set()
    for row in spec["documents"]:
        if row.get("role") == "bid":
            scope = (row.get("bidder"), row.get("round"), row.get("lot"))
            if scope in scopes:
                raise ValueError("Declare exactly one logical bid per bidder/round/lot; use ordered parts for volumes")
            scopes.add(scope)
    flattened, split = [], {}
    for row in spec["documents"]:
        row = dict(row)
        parts = row.pop("parts", None)
        if parts is None:
            if "source" in row:
                row["source"] = str((specification.parent / row["source"]).resolve())
            flattened.append(row)
            continue
        if row.get("role") != "bid" or "source" in row or not isinstance(parts, list) or len(parts) < 2:
            raise ValueError("Only bid documents may declare two or more ordered parts")
        if not SAFE_ID.fullmatch(str(row.get("id", ""))):
            raise ValueError("Invalid merged document ID")
        if row["id"] in split:
            raise ValueError("Duplicate merged document ID")
        split[row["id"]] = (row, [])
        for number, part in enumerate(parts, 1):
            if set(part) != {"source", "label"} or not isinstance(part["label"], str) or not part["label"].strip():
                raise ValueError("Each part requires only source and a human-readable volume label")
            identifier = row["id"] + f"_v{number:02d}"
            flattened.append({**row, "id": identifier, "source": str((specification.parent / part["source"]).resolve())})
            split[row["id"]][1].append((identifier, part["label"]))
    active_ids = [row["id"] for row in spec["documents"]]
    if len(set(active_ids)) != len(active_ids) or set(split) & {row["id"] for row in flattened}:
        raise ValueError("Duplicate or colliding document ID")
    workspace.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".split-bids-", dir=workspace.parent) as temporary:
        temporary = Path(temporary)
        clean = temporary / "inputs.json"
        atomic(clean, {**spec, "documents": flattened})
        staged = temporary / "workspace"
        originals = stage_manifest(clean, staged)
        project = staged / "project_complete"
        by_id = {doc["id"]: doc for doc in originals["documents"]}
        documents = []
        validation = []
        for source in spec["documents"]:
            identifier = source["id"]
            if identifier not in split:
                documents.append(by_id[identifier])
                continue
            row, parts = split[identifier]
            merged = pdfium.PdfDocument.new()
            mapping, cursor, boundaries = [], 1, []
            try:
                for part_id, label in parts:
                    part = by_id[part_id]
                    with pdfium.PdfDocument(project / part["path"]) as pdf:
                        merged.import_pages(pdf)
                        for index in sorted({0, len(pdf) - 1}):
                            with closing(pdf[index]) as page:
                                bitmap = page.render(scale=0.15)
                                boundaries.append((cursor + index - 1, hashlib.sha256(bitmap.to_pil().tobytes()).hexdigest()))
                                bitmap.close()
                        mapping.append({**part, "label": label, "merged_page_start": cursor, "merged_page_end": cursor + len(pdf) - 1})
                        cursor += len(pdf)
                path = Path("documents") / identifier / "完整投标书.pdf"
                target = project / path
                target.parent.mkdir(parents=True)
                merged.save(target)
            finally:
                merged.close()
            with pdfium.PdfDocument(target) as pdf:
                if len(pdf) != cursor - 1:
                    raise ValueError("Merged PDF page count differs from part sum")
                for index, expected in boundaries:
                    with closing(pdf[index]) as page:
                        bitmap = page.render(scale=0.15)
                        actual = hashlib.sha256(bitmap.to_pil().tobytes()).hexdigest()
                        bitmap.close()
                    if actual != expected:
                        raise ValueError("Merge changed a boundary page rendering")
            doc = {**row, "path": str(path), "original_pages": cursor - 1, "expected_sha256": file_hash(target), "derived": "lossless_page_concatenation", "source_parts": mapping, "page_map": f"page_maps/{identifier}.json"}
            atomic(project / doc["page_map"], {"merged_document_id": identifier, "merged_sha256": doc["expected_sha256"], "source_parts": mapping})
            documents.append(doc)
            validation.append({"document_id": identifier, "pages": cursor - 1, "boundary_pages_verified": len(boundaries), "pixel_match": True})
        original_path = project / "originals-manifest.json"
        atomic(original_path, originals)
        manifest = {
            **originals,
            "documents": documents,
            "preprocessing": {"version": VERSION, "original_manifest": original_path.name, "original_manifest_sha256": file_hash(original_path), "original_rules": sorted(ORIGINAL_RULES)},
            "scope_note": originals["scope_note"] + " 正文投标书已按明确分册顺序拼页，原件字节保留；页码为合并版物理页，source_parts提供原分册页码。M10/M11/M12仅审查原始分册，不使用合并产生的元数据、字体及结构作判断。",
        }
        atomic(project / "manifest.json", manifest)
        validation_result = validate_split_project(project)
        atomic(staged / "preprocessing-validation.json", {**validation_result, "boundary_checks": validation, "original_files_unchanged": True})
        atomic(staged / "operator-inputs.json", spec)
        staged.rename(workspace)
    return manifest


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--workspace", required=True, type=Path)
    args = parser.parse_args()
    manifest = prepare_split_bids(args.inputs, args.workspace)
    print(json.dumps({"workspace": str(args.workspace), "reading_documents": len(manifest["documents"]), "validation": validate_split_project(args.workspace / "project_complete")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
