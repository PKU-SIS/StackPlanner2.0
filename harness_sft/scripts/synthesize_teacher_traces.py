"""Phase 1 Off-Peak Teacher Closed-Loop Trajectory Synthesis & Role-SFT Builder (CLaSP).

1. Materializes deterministic, strictly leak-free pure-train synthesis panels:
   - `nba_train137`    : All 137 pure-train RuleArena-NBA tasks (0 group overlap with dev36 or test43)
   - `fin_train240`    : Stratified 240 pure-train FinAuditing tasks (80 FinRE + 80 FinMR + 80 FinSM,
                         0 group overlap with val124 or test220)
   - `clause_train180` : Stratified 180 pure-train CLAUSE L1 tasks (36 per category across 5 categories,
                         unique base contracts prioritized, 0 overlap with val501 or test500)
2. Executes `sp2_closed_mono` with `CLASP_RECORD_ROLE_TRACES=1` and DeepSeek off-peak guard.
3. Scores every trajectory with official `evaluate_sp_benchmarks.py` and extracts outcome-verified
   `central_sft.jsonl`, `researcher_sft.jsonl`, and `coder_sft.jsonl` via `extract_role_sft_dataset.py`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("CLASP_REPO_ROOT", "/data/pkuiti/qiuzh/harness-sft/repo/StackPlanner2.0-mono")

from deepseek_offpeak_guard import wait_for_deepseek_offpeak
from run_phase0_suite import (
    HARNESS_ROOT,
    MODEL_PROFILES,
    PANELS_MANIFEST,
    RUNTIME_PY,
    build_env,
    run_sharded_inference,
    write_eval_options,
)

SEED_SALT = "clasp-teacher-synth-v1-20261126"


def det_hash(s: str) -> str:
    return hashlib.sha256(f"{SEED_SALT}:{s}".encode("utf-8")).hexdigest()


def ensure_train_synth_panels() -> dict[str, dict]:
    panels = json.loads(PANELS_MANIFEST.read_text(encoding="utf-8"))
    synth_root = HARNESS_ROOT / "datasets/panels/v1/teacher_synth"
    synth_root.mkdir(parents=True, exist_ok=True)
    specs: dict[str, dict] = {}

    # 1. RuleArena-NBA: all 137 pure-train tasks
    nba_info = panels["rulearena_nba"]["train_pure_inline"]
    specs["nba_train137"] = {
        "benchmark": "dcc_inline",
        "dataset_source": "rulearena-nba-train137",
        "dataset_plugins": ["dcc_harness.preprocessing.native:make_inline_plugin"],
        "public_tasks": nba_info["public_tasks"],
        "eval_tasks": nba_info["public_tasks"],
        "dcc_bundle": nba_info["evaluation_bundle"],
        "max_actions": 14,
        "timeout": 900,
    }

    # 2. FinAuditing: stratified 240 pure-train tasks (80 FinRE + 80 FinMR + 80 FinSM)
    fin_info = panels["finauditing_files"]["train_pure_files"]
    fin_sub = synth_root / "fin_train240"
    fin_pub_tasks = fin_sub / "public/tasks.jsonl"
    if not fin_pub_tasks.exists():
        fin_pub_tasks.parent.mkdir(parents=True, exist_ok=True)
        src_pub_dir = Path(fin_info["public_tasks"]).parent
        for asset in ("documents", "rules", "contexts"):
            dst = fin_pub_tasks.parent / asset
            try:
                if not (dst.exists() or dst.is_symlink()):
                    dst.symlink_to((src_pub_dir / asset).resolve())
            except FileExistsError:
                pass
        all_fin = [json.loads(l) for l in Path(fin_info["public_tasks"]).read_text(encoding="utf-8").splitlines() if l.strip()]
        chosen_fin = []
        for sub_ds in ("finauditing_finre", "finauditing_finmr", "finauditing_finsm"):
            cands = sorted(
                [r for r in all_fin if r["metadata"]["dcc"]["dataset"] == sub_ds],
                key=lambda r: det_hash(r["id"]),
            )
            chosen_fin.extend(cands[:80])
        with fin_pub_tasks.open("w", encoding="utf-8") as f:
            for r in chosen_fin:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    specs["fin_train240"] = {
        "benchmark": "dcc_files",
        "dataset_source": "finauditing-train240",
        "dataset_plugins": ["dcc_harness.preprocessing.native:make_file_plugin"],
        "public_tasks": str(fin_pub_tasks),
        "eval_tasks": str(fin_pub_tasks),
        "dcc_bundle": fin_info["evaluation_bundle"],
        "max_actions": 16,
        "timeout": 900,
    }

    # 3. CLAUSE: stratified 180 pure-train tasks (36 per category, unique base contracts first)
    cl_sub = synth_root / "clause_train180"
    cl_pub_tasks = cl_sub / "public/tasks.jsonl"
    cl_priv_tasks = cl_sub / "private/tasks.jsonl"
    if not (cl_pub_tasks.exists() and cl_priv_tasks.exists()):
        cl_pub_tasks.parent.mkdir(parents=True, exist_ok=True)
        cl_priv_tasks.parent.mkdir(parents=True, exist_ok=True)
        rel = HARNESS_ROOT / "datasets/releases/clause-eval3-v1/train"
        doc_link = cl_pub_tasks.parent / "documents"
        if not (doc_link.exists() or doc_link.is_symlink()):
            doc_link.symlink_to((rel / "public/documents").resolve())
        pub_rows = {
            r["id"]: r
            for r in (json.loads(l) for l in (rel / "public/clause-files-l1-tasks.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())
        }
        priv_rows = [
            json.loads(l)
            for l in (rel / "private/clause-files-l1-tasks.jsonl").read_text(encoding="utf-8").splitlines()
            if l.strip()
        ]
        by_cat: dict[str, list[dict]] = defaultdict(list)
        seen_groups: set[str] = set()
        for r in sorted(priv_rows, key=lambda x: det_hash(x["id"])):
            gid = r["metadata"].get("original_group_id") or r["id"]
            if gid in seen_groups:
                continue
            seen_groups.add(gid)
            by_cat[r["metadata"]["category"]].append(r)
        chosen_ids = []
        for cat in sorted(by_cat):
            chosen_ids.extend([r["id"] for r in by_cat[cat][:36]])
        priv_by_id = {r["id"]: r for r in priv_rows}
        with cl_pub_tasks.open("w", encoding="utf-8") as fp, cl_priv_tasks.open("w", encoding="utf-8") as fq:
            for cid in chosen_ids:
                fp.write(json.dumps(pub_rows[cid], ensure_ascii=False) + "\n")
                fq.write(json.dumps(priv_by_id[cid], ensure_ascii=False) + "\n")
    specs["clause_train180"] = {
        "benchmark": "clause",
        "dataset_source": "clause-train180",
        "dataset_plugins": [],
        "public_tasks": str(cl_pub_tasks),
        "eval_tasks": str(cl_priv_tasks),
        "dcc_bundle": None,
        "max_actions": 16,
        "timeout": 1200,
    }
    return specs


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-root", type=Path, default=HARNESS_ROOT / "runs/phase1_teacher_synth_20261126")
    p.add_argument("--panels", nargs="+", default=["nba_train137", "fin_train240", "clause_train180"])
    p.add_argument("--teacher", default="deepseek-flash", choices=list(MODEL_PROFILES.keys()))
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    repo_mono = HARNESS_ROOT / "repo/StackPlanner2.0-mono"
    os.environ["CLASP_REPO_ROOT"] = str(repo_mono)
    specs = ensure_train_synth_panels()
    prof = MODEL_PROFILES[args.teacher]
    args.out_root.mkdir(parents=True, exist_ok=True)

    extracted_dirs: list[Path] = []
    for pname in args.panels:
        spec = specs[pname]
        arm_dir = args.out_root / f"{pname}__{args.teacher}__sp2_closed_mono"
        infer_dir = arm_dir / "inference"
        eval_dir = arm_dir / "eval"
        sft_dir = arm_dir / "sft_extracted"

        if prof["api_key_mode"] == "deepseek":
            wait_for_deepseek_offpeak()
        env = build_env(prof["api_key_mode"], spec["dcc_bundle"])
        env["CLASP_RECORD_ROLE_TRACES"] = "1"

        print(f"[synth] Launching teacher synthesis: {pname} | {args.teacher} (workers={args.workers})", flush=True)
        run_sharded_inference(
            arm_dir=arm_dir,
            infer_dir=infer_dir,
            spec=spec,
            prof=prof,
            mode="sp2_closed_mono",
            seed=args.seed,
            workers=args.workers,
            env=env,
        )

        if not (eval_dir / "report.json").exists():
            if spec["benchmark"] == "dcc_files":
                wait_for_deepseek_offpeak()
            opts_path = write_eval_options(spec, arm_dir / "eval_options.json")
            eval_cmd = [
                str(RUNTIME_PY), "-B", "scripts/evaluate_sp_benchmarks.py",
                "--benchmark", spec["benchmark"],
                "--tasks", spec["eval_tasks"],
                "--run-dir", str(infer_dir),
                "--output-dir", str(eval_dir),
                "--options", str(opts_path),
                "--allow-partial",
            ]
            for dp in spec["dataset_plugins"]:
                eval_cmd.extend(["--dataset-plugin", dp])
            subprocess.run(eval_cmd, cwd=repo_mono, env=env, check=False)

        subprocess.run([
            str(RUNTIME_PY), "-B", str(HARNESS_ROOT / "extract_role_sft_dataset.py"),
            "--infer-dir", str(infer_dir),
            "--eval-dir", str(eval_dir),
            "--out-dir", str(sft_dir),
            "--repo-root", str(repo_mono),
        ], env=env, check=True)
        extracted_dirs.append(sft_dir)

    # Merge role-separated datasets across all synthesized panels
    merged_sft = args.out_root / "merged_role_sft"
    merged_sft.mkdir(parents=True, exist_ok=True)
    counts = {}
    for fname in ("central_sft.jsonl", "researcher_sft.jsonl", "coder_sft.jsonl"):
        rows = []
        for d in extracted_dirs:
            fp = d / fname
            if fp.exists():
                rows.extend([l for l in fp.read_text(encoding="utf-8").splitlines() if l.strip()])
        (merged_sft / fname).write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
        counts[fname] = len(rows)

    # Also write combined specialist dataset (researcher + coder) for 1-adapter Specialist-SFT ablation
    spec_rows = []
    for fname in ("researcher_sft.jsonl", "coder_sft.jsonl"):
        fp = merged_sft / fname
        if fp.exists():
            spec_rows.extend([l for l in fp.read_text(encoding="utf-8").splitlines() if l.strip()])
    (merged_sft / "specialist_sft.jsonl").write_text("\n".join(spec_rows) + ("\n" if spec_rows else ""), encoding="utf-8")
    counts["specialist_sft.jsonl"] = len(spec_rows)
    (merged_sft / "manifest.json").write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
    print("[synth] Merged Role-SFT counts:", json.dumps(counts, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
