"""Phase 1 2x2 Role-SFT Attribution Matrix Runner via vLLM Multi-LoRA (CLaSP).

Evaluates all 4 cells of the Multi-Role Credit Assignment Matrix (+ Single-ReAct baseline)
against a single live vLLM Multi-LoRA endpoint (zero server restarts between cells):

  - `B0_react_base`      : Single-Agent ReAct (`base_model`, no multi-agent harness)
  - `M00_base_base`      : Central = `base_model`, Specialists = `base_model` (`sp2_closed_mono`)
  - `M10_central_only`   : Central = `central-lora`, Specialists = `base_model` (`sp2_closed_mono`)
  - `M01_spec_only`      : Central = `base_model`, Researcher = `researcher-lora`, Coder = `coder-lora` (`sp2_closed_mono`)
  - `M11_clasp_co_sft`   : Central = `central-lora`, Researcher = `researcher-lora`, Coder = `coder-lora` (`sp2_closed_mono`)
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
    RUNTIME_PY,
    build_env,
    load_panels,
    resolve_panel_spec,
    run_sharded_inference,
    write_eval_options,
)


MATRIX_ARMS = {
    "B0_react_base": {
        "mode": "single_react",
        "central": "base",
        "researcher": "base",
        "coder": "base",
    },
    "B1_react_sft": {
        "mode": "single_react",
        "central": "react-lora",
        "researcher": "react-lora",
        "coder": "react-lora",
    },
    "M00_base_base": {
        "mode": "sp2_closed_mono",
        "central": "base",
        "researcher": "base",
        "coder": "base",
    },
    "M10_central_only": {
        "mode": "sp2_closed_mono",
        "central": "central-lora",
        "researcher": "base",
        "coder": "base",
    },
    "M01_spec_only": {
        "mode": "sp2_closed_mono",
        "central": "base",
        "researcher": "researcher-lora",
        "coder": "coder-lora",
    },
    "M11_clasp_co_sft": {
        "mode": "sp2_closed_mono",
        "central": "central-lora",
        "researcher": "researcher-lora",
        "coder": "coder-lora",
    },
}


def build_role_prof(
    *,
    base_url: str,
    base_model_name: str,
    arm_cfg: dict,
    max_tokens: int = 4096,
) -> dict:
    def resolve_name(tag: str) -> str:
        return base_model_name if tag == "base" else tag

    return {
        "base_url": base_url,
        "model": resolve_name(arm_cfg["central"]),
        "researcher_model": None if arm_cfg["researcher"] == arm_cfg["central"] else resolve_name(arm_cfg["researcher"]),
        "coder_model": None if arm_cfg["coder"] == arm_cfg["central"] else resolve_name(arm_cfg["coder"]),
        "api_key_mode": "empty",
        "recover_qwen": True,
        "thinking": "disabled",
        "max_tokens": max_tokens,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--suite-dir", type=Path, default=HARNESS_ROOT / "runs/phase1_matrix_4b_20261126")
    p.add_argument("--base-url", default="http://127.0.0.1:8015/v1")
    p.add_argument("--base-model-name", default="Qwen3.5-4B")
    p.add_argument("--panels", nargs="+", default=["nba_dev36", "fin_canary18", "clause_canary20"])
    p.add_argument("--arms", nargs="+", default=list(MATRIX_ARMS.keys()))
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    repo_mono = HARNESS_ROOT / "repo/StackPlanner2.0-mono"
    os.environ["CLASP_REPO_ROOT"] = str(repo_mono)
    panels = load_panels()
    args.suite_dir.mkdir(parents=True, exist_ok=True)

    for panel_name in args.panels:
        spec = resolve_panel_spec(panel_name, panels)
        for arm_key in args.arms:
            arm_cfg = MATRIX_ARMS[arm_key]
            prof = build_role_prof(
                base_url=args.base_url,
                base_model_name=args.base_model_name,
                arm_cfg=arm_cfg,
            )
            arm_dir = args.suite_dir / f"{panel_name}__{args.base_model_name}__{arm_key}"
            infer_dir = arm_dir / "inference"
            eval_dir = arm_dir / f"eval_{int(time.time())}"
            env = build_env("empty", spec["dcc_bundle"])

            if list(arm_dir.glob("eval_*/report.json")):
                print(f"[matrix] {panel_name} | {arm_key} already has eval report.json; skipping.", flush=True)
                continue

            skip_infer = False
            if (infer_dir / "manifest.json").exists() and (infer_dir / "predictions.jsonl").exists():
                src_tasks = [
                    ln for ln in Path(spec["public_tasks"]).read_text(encoding="utf-8").splitlines() if ln.strip()
                ]
                preds = [
                    json.loads(ln)
                    for ln in (infer_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
                    if ln.strip()
                ]
                infra_cnt = sum(1 for r in preds if r.get("error_kind") == "infrastructure_error")
                if len(preds) >= len(src_tasks) and infra_cnt == 0:
                    print(
                        f"[matrix] {panel_name} | {arm_key} already has {len(preds)}/{len(src_tasks)} predictions (infra=0); skipping inference.",
                        flush=True,
                    )
                    skip_infer = True

            if not skip_infer:
                print(
                    f"[matrix] {panel_name} | {arm_key} -> central={prof['model']} res={prof.get('researcher_model')} cod={prof.get('coder_model')}",
                    flush=True,
                )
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

            if list(arm_dir.glob("eval_*/report.json")):
                print(f"[matrix] {panel_name} | {arm_key} already has eval report.json; skipping eval.", flush=True)
                continue

            deferred_flag = arm_dir / "deferred_eval_queued.flag"
            if spec["benchmark"] == "dcc_files" and not is_deepseek_offpeak()[0] and deferred_flag.exists():
                print(f"[matrix] {panel_name} | {arm_key} already queued for off-peak FinMR judge; skipping.", flush=True)
                continue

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
                print(f"[matrix] {panel_name} | {arm_key} finished during DeepSeek peak; deferring FinMR judge to next off-peak window without blocking local vLLM!", flush=True)
                deferred_flag.write_text(f"queued_at={int(time.time())}\n", encoding="utf-8")
                bg_code = (
                    "import subprocess, sys; sys.path.insert(0, '/data/pkuiti/qiuzh/harness-sft'); "
                    "from deepseek_offpeak_guard import wait_for_deepseek_offpeak; "
                    "wait_for_deepseek_offpeak(); "
                    f"subprocess.run({eval_cmd!r}, cwd={str(repo_mono)!r}, check=False)"
                )
                subprocess.Popen(
                    [str(RUNTIME_PY), "-B", "-c", bg_code],
                    env=env,
                    start_new_session=True,
                )
            else:
                if spec["benchmark"] == "dcc_files":
                    wait_for_deepseek_offpeak()
                subprocess.run(eval_cmd, cwd=repo_mono, env=env, check=False)

    subprocess.run([str(RUNTIME_PY), "-B", str(HARNESS_ROOT / "analyze_phase0_suite.py"), str(args.suite_dir)], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
