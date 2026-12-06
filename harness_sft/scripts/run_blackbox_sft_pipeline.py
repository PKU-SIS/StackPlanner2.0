"""Black-Box Teacher Trajectory Collector & Evaluator Runner (CLaSP Phase 2).

1. `collect` subcommand:
   Runs `deepseek-flash` over `nba_train137` + `fin_train240` (`377` tasks total, NO CLAUSE)
   with `CLASP_RECORD_INTERFACE_CALLS=1` during DeepSeek off-peak hours, then runs official
   offline evaluation (`scores.jsonl`) so only verified-correct rollouts enter the prefix tree.

2. `eval` subcommand:
   Evaluates the 3 Black-Box SFT arms (`BB_Central_Only`, `BB_All_Shared`, `BB_All_RoleSep`)
   on `Qwen3.5-4B` across `nba_dev36` and `fin_canary18`.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

os.environ.setdefault("CLASP_REPO_ROOT", "/data/pkuiti/qiuzh/harness-sft/repo/StackPlanner2.0-mono")

from deepseek_offpeak_guard import is_deepseek_offpeak, wait_for_deepseek_offpeak
from run_phase0_suite import (
    HARNESS_ROOT,
    MODEL_PROFILES,
    RUNTIME_PY,
    build_env,
    load_panels,
    resolve_panel_spec,
    run_sharded_inference,
    write_eval_options,
)
from synthesize_teacher_traces import ensure_train_synth_panels


BB_EVAL_ARMS = {
    "BB_Central_Only": {
        "mode": "sp2_closed_mono",
        "central": "bb-central-lora",
        "researcher": "base",
        "coder": "base",
    },
    "BB_All_Shared": {
        "mode": "sp2_closed_mono",
        "central": "bb-shared-all-lora",
        "researcher": "bb-shared-all-lora",
        "coder": "bb-shared-all-lora",
    },
    "BB_All_RoleSep": {
        "mode": "sp2_closed_mono",
        "central": "bb-central-lora",
        "researcher": "bb-researcher-lora",
        "coder": "bb-coder-lora",
    },
}


def run_collect(args: argparse.Namespace) -> int:
    repo_mono = HARNESS_ROOT / "repo/StackPlanner2.0-mono"
    train_specs = ensure_train_synth_panels()
    prof = dict(MODEL_PROFILES[args.teacher])
    args.out_root.mkdir(parents=True, exist_ok=True)

    for panel_name in args.train_panels:
        wait_for_deepseek_offpeak()
        spec = dict(train_specs[panel_name])
        spec["timeout"] = 1800
        arm_dir = args.out_root / f"{panel_name}__{args.teacher}__sp2_closed_mono"
        infer_dir = arm_dir / "inference"
        eval_dir = arm_dir / f"eval_{int(time.time())}"

        env = build_env(prof["api_key_mode"], spec["dcc_bundle"])
        env["CLASP_RECORD_INTERFACE_CALLS"] = "1"
        env["CLASP_RECORD_ROLE_TRACES"] = "0"

        print(f"[bb-collect] Collecting black-box interface calls: {panel_name} | {args.teacher} (workers={args.workers})", flush=True)
        t0 = time.time()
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
        print(f"[bb-collect] Finished inference for {panel_name} in {time.time() - t0:.1f}s", flush=True)

        existing_evals = sorted([d for d in arm_dir.glob("eval_*") if (d / "scores.jsonl").exists()])
        if existing_evals:
            print(f"[bb-collect] {panel_name} already has scores.jsonl at {existing_evals[-1]}; skipping eval.", flush=True)
            continue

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
    return 0


def run_eval(args: argparse.Namespace) -> int:
    repo_mono = HARNESS_ROOT / "repo/StackPlanner2.0-mono"
    panels = load_panels()
    args.suite_dir.mkdir(parents=True, exist_ok=True)

    for panel_name in args.panels:
        spec = resolve_panel_spec(panel_name, panels)
        for arm_key in args.arms:
            arm_cfg = BB_EVAL_ARMS[arm_key]
            c_name = args.base_model_name if arm_cfg["central"] == "base" else arm_cfg["central"]
            r_name = args.base_model_name if arm_cfg["researcher"] == "base" else arm_cfg["researcher"]
            k_name = args.base_model_name if arm_cfg["coder"] == "base" else arm_cfg["coder"]
            prof = {
                "base_url": args.base_url,
                "model": c_name,
                "researcher_model": None if r_name == c_name else r_name,
                "coder_model": None if k_name == c_name else k_name,
                "api_key_mode": "empty",
                "recover_qwen": True,
                "thinking": "disabled",
                "max_tokens": 4096,
            }
            arm_dir = args.suite_dir / f"{panel_name}__{args.base_model_name}__{arm_key}"
            infer_dir = arm_dir / "inference"
            eval_dir = arm_dir / f"eval_{int(time.time())}"
            env = build_env("empty", spec["dcc_bundle"])

            if list(arm_dir.glob("eval_*/report.json")):
                print(f"[bb-eval] {panel_name} | {arm_key} already scored; skipping.", flush=True)
                continue

            print(f"[bb-eval] {panel_name} | {arm_key} -> central={prof['model']} res={prof.get('researcher_model')} cod={prof.get('coder_model')}", flush=True)
            run_sharded_inference(
                arm_dir=arm_dir,
                infer_dir=infer_dir,
                spec=spec,
                prof=prof,
                mode=arm_cfg["mode"],
                seed=args.seed,
                workers=args.workers,
                env=env,
            )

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

            if spec["benchmark"] == "dcc_files" and not is_deepseek_offpeak()[0]:
                wait_for_deepseek_offpeak()
            subprocess.run(eval_cmd, cwd=repo_mono, env=env, check=False)

    subprocess.run([str(RUNTIME_PY), "-B", str(HARNESS_ROOT / "analyze_phase0_suite.py"), str(args.suite_dir)], check=False)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    pc = sub.add_parser("collect")
    pc.add_argument("--out-root", type=Path, default=HARNESS_ROOT / "runs/phase2_bb_teacher_20261128")
    pc.add_argument("--teacher", default="deepseek-flash")
    pc.add_argument("--train-panels", nargs="+", default=["nba_train137", "fin_train240"])
    pc.add_argument("--workers", type=int, default=8)
    pc.add_argument("--seed", type=int, default=42)

    pe = sub.add_parser("eval")
    pe.add_argument("--suite-dir", type=Path, default=HARNESS_ROOT / "runs/phase2_bb_eval_4b_20261128")
    pe.add_argument("--base-url", default="http://127.0.0.1:18015/v1")
    pe.add_argument("--base-model-name", default="Qwen3.5-4B")
    pe.add_argument("--panels", nargs="+", default=["nba_dev36", "fin_canary18"])
    pe.add_argument("--arms", nargs="+", default=list(BB_EVAL_ARMS.keys()))
    pe.add_argument("--workers", type=int, default=4)
    pe.add_argument("--seed", type=int, default=42)

    args = p.parse_args()
    return run_collect(args) if args.cmd == "collect" else run_eval(args)


if __name__ == "__main__":
    raise SystemExit(main())
