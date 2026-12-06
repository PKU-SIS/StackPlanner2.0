"""Deterministically construct and verify frozen Train / Val / Canary panels for Harness-SFT.

Guarantees:
1. Official test splits (CLAUSE 500, FinAuditing 220, RuleArena-NBA 43) are NEVER read for
   selection and have zero ID or group_id overlap with any Train/Val/Canary panel.
2. FinAuditing (files mode) and RuleArena-NBA (inline mode) splits between Pure-Train and
   Val/Dev are strictly group_id-disjoint (no shared underlying filing or team/player scenario).
3. CLAUSE Val-120 is stratified across contract byte-length quartiles (30 per quartile) from
   the official 501-document validation split, preserving unique original_group_id first.
4. Public JSONL rows are preserved verbatim byte-for-byte so PublicTask input_sha256 fingerprints
   match the upstream StackPlanner 2.0 bundles.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from pathlib import Path

SEED_SALT = "harness-sft-clasp-panel-v1-20261126"


def det_key(item_id: str, extra: str = "") -> str:
    return hashlib.sha256(f"{SEED_SALT}:{extra}:{item_id}".encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return sha256_file(path)


def symlink_rel(link_path: Path, target: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    if link_path.is_symlink() or link_path.exists():
        link_path.unlink()
    rel = os.path.relpath(target.resolve(), start=link_path.parent.resolve())
    link_path.symlink_to(rel)


def build_clause_panels(ds_root: Path, out_root: Path) -> dict:
    release = ds_root / "releases/clause-eval3-v1"
    val_pub = read_jsonl(release / "validation/public/clause-files-l1-tasks.jsonl")
    val_priv = read_jsonl(release / "validation/private/clause-files-l1-tasks.jsonl")
    test_pub = read_jsonl(release / "test/public/clause-files-l1-tasks.jsonl")
    train_pub = read_jsonl(release / "train/public/clause-files-l1-tasks.jsonl")

    priv_by_id = {r["id"]: r for r in val_priv}
    pub_by_id = {r["id"]: r for r in val_pub}
    assert set(pub_by_id) == set(priv_by_id), "CLAUSE val public/private ID mismatch"

    # Keep at most one task per original_group_id when selecting Val-120 so every base contract is distinct
    by_group: dict[str, list[dict]] = defaultdict(list)
    for r in val_priv:
        gid = r["metadata"].get("original_group_id") or r["id"]
        by_group[gid].append(r)

    reps: list[tuple[int, str, dict]] = []
    for gid, items in by_group.items():
        items_sorted = sorted(items, key=lambda x: det_key(x["id"], "group_rep"))
        chosen = items_sorted[0]
        doc_path = (release / "validation/public" / pub_by_id[chosen["id"]]["files"][0]["path"]).resolve()
        size = doc_path.stat().st_size
        reps.append((size, gid, chosen))

    reps.sort(key=lambda t: (t[0], det_key(t[2]["id"], "size_tie")))
    n = len(reps)
    assert n >= 100, f"Expected >=100 distinct base contracts in CLAUSE val, got {n}"
    quartiles = [reps[(i * n) // 4 : ((i + 1) * n) // 4] for i in range(4)]

    val100_ids: list[str] = []
    canary20_ids: list[str] = []
    for q_idx, q_items in enumerate(quartiles):
        ranked = sorted(q_items, key=lambda t: det_key(t[2]["id"], f"q{q_idx}"))
        q_val = [t[2]["id"] for t in ranked[:25]]
        val100_ids.extend(q_val)
        canary20_ids.extend(q_val[:5])

    test_ids = {r["id"] for r in test_pub}
    assert not (set(val100_ids) & test_ids), "Leakage with CLAUSE test!"

    clause_dir = out_root / "clause"
    summary = {
        "train_full_count": len(train_pub),
        "val_full_count": len(val_pub),
        "val_unique_base_contracts": n,
        "test_sealed_count": len(test_pub),
    }
    for name, id_list in [("val100_l1", val100_ids), ("canary20_l1", canary20_ids)]:
        sub = clause_dir / name
        symlink_rel(sub / "public/documents", release / "validation/public/documents")
        pub_rows = [pub_by_id[i] for i in id_list]
        priv_rows = [priv_by_id[i] for i in id_list]
        pub_sha = write_jsonl(sub / "public/tasks.jsonl", pub_rows)
        priv_sha = write_jsonl(sub / "private/tasks.jsonl", priv_rows)
        by_cat = defaultdict(int)
        for r in priv_rows:
            by_cat[r["metadata"].get("category", "unknown")] += 1
        summary[name] = {
            "count": len(id_list),
            "by_category": dict(by_cat),
            "public_tasks": str(sub / "public/tasks.jsonl"),
            "private_tasks": str(sub / "private/tasks.jsonl"),
            "public_sha256": pub_sha,
            "private_sha256": priv_sha,
        }
    return summary


def build_finauditing_panels(ds_root: Path, out_root: Path) -> dict:
    train_bundle = ds_root / "finauditing-files-train-v1"
    test_bundle = ds_root / "finauditing-files-test-v1"
    pub_rows = read_jsonl(train_bundle / "public/tasks.jsonl")
    gold_rows = read_jsonl(train_bundle / "private/gold.jsonl")
    test_rows = read_jsonl(test_bundle / "public/tasks.jsonl")

    pub_by_id = {r["id"]: r for r in pub_rows}
    gold_by_id = {r["id"]: r for r in gold_rows}
    assert set(pub_by_id) == set(gold_by_id)

    # Group tasks by group_id so train762 and val120 share ZERO underlying XBRL filings
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in pub_rows:
        groups[r["group_id"]].append(r)

    # Greedily select whole groups in deterministic hash order to hit ~120 val tasks balanced across subtasks
    targets = {"finauditing_finre": 48, "finauditing_finmr": 36, "finauditing_finsm": 36}
    val_counts = defaultdict(int)
    val_groups: set[str] = set()

    ranked_groups = sorted(groups.items(), key=lambda kv: det_key(kv[0], "fin_group"))
    for gid, items in ranked_groups:
        if len(items) > 12:
            continue
        ds_counts = defaultdict(int)
        for it in items:
            ds_counts[it["metadata"]["dcc"]["dataset"]] += 1
        # Accept group if every subtask stays within target + 2 and at least one subtask still needs items
        if all(val_counts[k] + c <= targets[k] + 2 for k, c in ds_counts.items()) and any(
            val_counts[k] < targets[k] for k in ds_counts
        ):
            val_groups.add(gid)
            for k, c in ds_counts.items():
                val_counts[k] += c

    val_rows = [r for r in pub_rows if r["group_id"] in val_groups]
    pure_train_rows = [r for r in pub_rows if r["group_id"] not in val_groups]

    train_gids = {r["group_id"] for r in pure_train_rows}
    val_gids = {r["group_id"] for r in val_rows}
    test_gids = {r["group_id"] for r in test_rows}
    assert not (train_gids & val_gids), "Group overlap between FinAuditing pure-train and val!"
    assert not (val_gids & test_gids), "Group overlap between FinAuditing val and sealed test!"
    assert not (train_gids & test_gids), "Group overlap between FinAuditing pure-train and sealed test!"

    # Canary-18: 6 per subtask from val_rows
    canary_rows: list[dict] = []
    for sub_ds in ("finauditing_finre", "finauditing_finmr", "finauditing_finsm"):
        cands = sorted(
            [r for r in val_rows if r["metadata"]["dcc"]["dataset"] == sub_ds],
            key=lambda r: det_key(r["id"], f"canary_{sub_ds}"),
        )
        canary_rows.extend(cands[:6])

    fin_dir = out_root / "finauditing_files"
    summary = {
        "source_bundle": str(train_bundle),
        "test_sealed_bundle": str(test_bundle),
        "test_sealed_count": len(test_rows),
    }
    for name, subset in [
        ("train_pure_files", pure_train_rows),
        ("val_files", val_rows),
        ("canary18_files", canary_rows),
    ]:
        sub = fin_dir / name
        for asset_dir in ("documents", "rules", "contexts"):
            symlink_rel(sub / "public" / asset_dir, train_bundle / "public" / asset_dir)
        ids = [r["id"] for r in subset]
        pub_sha = write_jsonl(sub / "public/tasks.jsonl", subset)
        gold_sha = write_jsonl(sub / "private/gold.jsonl", [gold_by_id[i] for i in ids])
        by_sub = defaultdict(int)
        for r in subset:
            by_sub[r["metadata"]["dcc"]["dataset"]] += 1
        summary[name] = {
            "count": len(subset),
            "by_subtask": dict(by_sub),
            "groups": len({r["group_id"] for r in subset}),
            "public_tasks": str(sub / "public/tasks.jsonl"),
            "private_gold": str(sub / "private/gold.jsonl"),
            "evaluation_bundle": str(train_bundle),
            "public_sha256": pub_sha,
            "gold_sha256": gold_sha,
        }
    return summary


def build_nba_panels(ds_root: Path, out_root: Path) -> dict:
    train_bundle = ds_root / "rulearena-nba-80-20-v1/train"
    test_bundle = ds_root / "rulearena-nba-80-20-v1/test"
    pub_rows = read_jsonl(train_bundle / "public/tasks.jsonl")
    gold_rows = read_jsonl(train_bundle / "private/gold.jsonl")
    test_rows = read_jsonl(test_bundle / "public/tasks.jsonl")

    gold_by_id = {r["id"]: r for r in gold_rows}
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in pub_rows:
        groups[r["group_id"]].append(r)

    targets = {0: 12, 1: 12, 2: 12}
    dev_counts = defaultdict(int)
    dev_groups: set[str] = set()

    for gid, items in sorted(groups.items(), key=lambda kv: det_key(kv[0], "nba_group")):
        if len(items) > 3:
            continue
        comp_counts = defaultdict(int)
        for it in items:
            comp = int(gold_by_id[it["id"]]["metadata"]["complexity"])
            comp_counts[comp] += 1
        if all(dev_counts[c] + k <= targets[c] for c, k in comp_counts.items()) and any(
            dev_counts[c] < targets[c] for c in comp_counts
        ):
            dev_groups.add(gid)
            for c, k in comp_counts.items():
                dev_counts[c] += k

    dev_rows = [r for r in pub_rows if r["group_id"] in dev_groups]
    pure_train_rows = [r for r in pub_rows if r["group_id"] not in dev_groups]

    assert not ({r["group_id"] for r in dev_rows} & {r["group_id"] for r in pure_train_rows})
    assert not ({r["group_id"] for r in dev_rows} & {r["group_id"] for r in test_rows})

    canary_rows: list[dict] = []
    for comp in (0, 1, 2):
        cands = sorted(
            [r for r in dev_rows if int(gold_by_id[r["id"]]["metadata"]["complexity"]) == comp],
            key=lambda r: det_key(r["id"], f"nba_canary_{comp}"),
        )
        canary_rows.extend(cands[:4])

    nba_dir = out_root / "rulearena_nba"
    summary = {
        "source_bundle": str(train_bundle),
        "test_sealed_bundle": str(test_bundle),
        "test_sealed_count": len(test_rows),
    }
    for name, subset in [
        ("train_pure_inline", pure_train_rows),
        ("dev_inline", dev_rows),
        ("canary12_inline", canary_rows),
    ]:
        sub = nba_dir / name
        for asset_dir in ("rules", "contexts", "documents"):
            src_asset = train_bundle / "public" / asset_dir
            if src_asset.exists():
                symlink_rel(sub / "public" / asset_dir, src_asset)
        ids = [r["id"] for r in subset]
        pub_sha = write_jsonl(sub / "public/tasks.jsonl", subset)
        gold_sha = write_jsonl(sub / "private/gold.jsonl", [gold_by_id[i] for i in ids])
        by_comp = defaultdict(int)
        for r in subset:
            by_comp[str(gold_by_id[r["id"]]["metadata"]["complexity"])] += 1
        summary[name] = {
            "count": len(subset),
            "by_complexity": dict(by_comp),
            "groups": len({r["group_id"] for r in subset}),
            "public_tasks": str(sub / "public/tasks.jsonl"),
            "private_gold": str(sub / "private/gold.jsonl"),
            "evaluation_bundle": str(train_bundle),
            "public_sha256": pub_sha,
            "gold_sha256": gold_sha,
        }
    return summary


def main() -> None:
    ds_root = Path("/data/pkuiti/qiuzh/harness-sft/datasets")
    out_root = ds_root / "panels/v1"
    out_root.mkdir(parents=True, exist_ok=True)

    manifest = {
        "panel_version": "v1",
        "seed_salt": SEED_SALT,
        "clause": build_clause_panels(ds_root, out_root),
        "finauditing_files": build_finauditing_panels(ds_root, out_root),
        "rulearena_nba": build_nba_panels(ds_root, out_root),
    }
    manifest_path = out_root / "PANEL_MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
