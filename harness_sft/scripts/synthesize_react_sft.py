"""Off-Peak Teacher Single-Agent ReAct Trajectory Synthesis & SFT Builder (CoA Baseline).

Synthesizes `mode="single_react"` teacher trajectories (`deepseek-flash`, off-peak guarded)
on the exact same leak-free pure-train panels (`nba_train137`, `fin_train240`, `clause_train180`)
used for `role_sft_v1`, scores them with official `evaluate_sp_benchmarks.py`, and extracts
outcome-verified `react_sft.jsonl` for training `B1_react_sft` (`react-lora`).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

os.environ.setdefault("CLASP_REPO_ROOT", "/data/pkuiti/qiuzh/harness-sft/repo/StackPlanner2.0-mono")

from deepseek_offpeak_guard import wait_for_deepseek_offpeak
from run_phase0_suite import (
    HARNESS_ROOT,
    MODEL_PROFILES,
    RUNTIME_PY,
    build_env,
    run_sharded_inference,
    write_eval_options,
)
from synthesize_teacher_traces import ensure_train_synth_panels


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-root", type=Path, default=HARNESS_ROOT / "runs/phase1_react_synth_20261126")
    p.add_argument("--panels", nargs="+", default=["nba_train137", "fin_train240", "clause_train180"])
    p.add_argument("--teacher", default="deepseek-flash", choices=list(MODEL_PROFILES.keys()))
    p.add_argument("--workers", type=int, default=10)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--merged-out", type=Path, default=HARNESS_ROOT / "datasets/role_sft_v1/react_sft.jsonl")
    args = p.parse_args()

    repo_mono = HARNESS_ROOT / "repo/StackPlanner2.0-mono"
    os.environ["CLASP_REPO_ROOT"] = str(repo_mono)
    specs = ensure_train_synth_panels()
    prof = MODEL_PROFILES[args.teacher]
    args.out_root.mkdir(parents=True, exist_ok=True)

    per_panel_jsonls: list[Path] = []
    for pname in args.panels:
        spec = specs[pname]
        arm_dir = args.out_root / f"{pname}__{args.teacher}__single_react"
        infer_dir = arm_dir / "inference"
        eval_dir = arm_dir / "eval"
        out_jsonl = arm_dir / "react_sft.jsonl"

        if prof["api_key_mode"] == "deepseek":
            wait_for_deepseek_offpeak()
        env = build_env(prof["api_key_mode"], spec["dcc_bundle"])

        print(f"[react-synth] Launching {pname} | {args.teacher} | single_react (workers={args.workers})", flush=True)
        run_sharded_inference(
            arm_dir=arm_dir,
            infer_dir=infer_dir,
            spec=spec,
            prof=prof,
            mode="single_react",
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
            str(RUNTIME_PY), "-B", str(HARNESS_ROOT / "extract_react_sft_dataset.py"),
            "--infer-dir", str(infer_dir),
            "--eval-dir", str(eval_dir),
            "--out-jsonl", str(out_jsonl),
        ], env=env, check=True)
        per_panel_jsonls.append(out_jsonl)

    merged_rows: list[str] = []
    by_bench: dict[str, int] = {}
    for jp in per_panel_jsonls:
        if jp.exists():
            lines = [l for l in jp.read_text(encoding="utf-8").splitlines() if l.strip()]
            merged_rows.extend(lines)
            by_bench[jp.parent.name] = len(lines)

    args.merged_out.parent.mkdir(parents=True, exist_ok=True)
    args.merged_out.write_text("\n".join(merged_rows) + ("\n" if merged_rows else ""), encoding="utf-8")
    summary = {"total_react_sft": len(merged_rows), "by_panel": by_bench, "merged_out": str(args.merged_out)}
    (args.out_root / "manifest.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("[react-synth] Completed:", json.dumps(summary, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
