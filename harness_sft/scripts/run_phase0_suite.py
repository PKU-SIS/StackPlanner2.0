"""Phase 0 Clean Baseline & Harness Ablation Runner for Harness-SFT (CLaSP).

Runs and evaluates matched comparisons across:
  1. single_react : Single-agent ReAct with identical sandbox file/bash/check tools (no multi-agent harness)
  2. sp2_open     : Stock Open-Loop SP2 (with query-dedup & 4096/8192 max_tokens so no artificial truncation)
  3. sp2_closed   : Modified Closed-Loop SP2 (Mod-1 post-read verification + Mod-2 skip empty memory + Mod-3 dedup)

Features:
  - Process-level shard-and-merge parallelism (--workers N) with isolated DEER_FLOW_HOME/sandbox per worker,
    producing a merged inference directory 100% compatible with official `evaluate_sp_benchmarks.py`.
  - Enforces DeepSeek off-peak window (Asia/Shanghai) before and during any api.deepseek.com job.
  - Supports resumable execution and automatic offline evaluation + diagnostic table generation.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path

from deepseek_offpeak_guard import wait_for_deepseek_offpeak

HARNESS_ROOT = Path("/data/pkuiti/qiuzh/harness-sft")
REPO_ROOT = Path(os.environ.get("CLASP_REPO_ROOT", str(HARNESS_ROOT / "repo/StackPlanner2.0")))
PANELS_MANIFEST = HARNESS_ROOT / "datasets/panels/v1/PANEL_MANIFEST.json"
RUNTIME_PY = Path("/home/qiuzh/work/sp-research/runtime-venv/bin/python")
EXTRA_PYTHONPATH = "/data/pkuiti/qiuzh/harness-sft/pydeps:/home/qiuzh/nba-sft-transfer-20261112/deps"
NLTK_DATA_DIR = "/home/qiuzh/work/sp-research/dcc/resources/nltk_data"
DEEPSEEK_KEY_FILE = HARNESS_ROOT / ".secrets/deepseek_api_key"


MODEL_PROFILES = {
    "qwen3-8b": {
        "base_url": "http://127.0.0.1:18001/v1",
        "model": "Qwen3-8B",
        "api_key_mode": "empty",
        "recover_qwen": True,
        "thinking": "disabled",
        "max_tokens": 4096,
        "default_workers": 3,
    },
    "qwen3-32b": {
        "base_url": "http://127.0.0.1:8000/v1",
        "model": "Qwen3-32B",
        "api_key_mode": "empty",
        "recover_qwen": True,
        "thinking": "disabled",
        "max_tokens": 4096,
        "default_workers": 3,
    },
    "qwen3.5-4b": {
        "base_url": "http://127.0.0.1:8015/v1",
        "model": "Qwen3.5-4B",
        "api_key_mode": "empty",
        "recover_qwen": True,
        "thinking": "disabled",
        "max_tokens": 4096,
        "default_workers": 4,
    },
    "qwen3.5-9b": {
        "base_url": "http://127.0.0.1:8016/v1",
        "model": "Qwen3.5-9B",
        "api_key_mode": "empty",
        "recover_qwen": True,
        "thinking": "disabled",
        "max_tokens": 4096,
        "default_workers": 4,
    },
    "deepseek-flash": {
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-flash",
        "api_key_mode": "deepseek",
        "recover_qwen": False,
        "thinking": "disabled",
        "max_tokens": 8192,
        "default_workers": 6,
    },
    "deepseek-v4-pro": {
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-v4-pro",
        "api_key_mode": "deepseek",
        "recover_qwen": False,
        "thinking": "disabled",
        "max_tokens": 8192,
        "default_workers": 6,
    },
}


def load_panels() -> dict:
    return json.loads(PANELS_MANIFEST.read_text(encoding="utf-8"))


def build_env(api_key_mode: str, dcc_bundle: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{EXTRA_PYTHONPATH}:{existing_pp}" if existing_pp else EXTRA_PYTHONPATH
    env["NLTK_DATA"] = NLTK_DATA_DIR
    env["CLASP_RECORD_ROLE_TRACES"] = "1"
    if api_key_mode == "deepseek":
        key = DEEPSEEK_KEY_FILE.read_text(encoding="utf-8").strip()
        env["DCC_MODEL_API_KEY"] = key
        env["DCC_JUDGE_API_KEY"] = key
    else:
        env["DCC_MODEL_API_KEY"] = "EMPTY"
        if DEEPSEEK_KEY_FILE.exists():
            env["DCC_JUDGE_API_KEY"] = DEEPSEEK_KEY_FILE.read_text(encoding="utf-8").strip()
    if dcc_bundle:
        env["DCC_BUNDLE"] = dcc_bundle
    return env


def resolve_panel_spec(panel_name: str, panels: dict) -> dict:
    if panel_name in ("clause_canary20", "clause_val100"):
        key = "canary20_l1" if panel_name == "clause_canary20" else "val100_l1"
        info = panels["clause"][key]
        return {
            "benchmark": "clause",
            "dataset_source": f"clause-{key}",
            "dataset_plugins": [],
            "public_tasks": info["public_tasks"],
            "eval_tasks": info["private_tasks"],
            "dcc_bundle": None,
            "max_actions": 16,
            "timeout": 2400,
        }
    if panel_name in ("fin_canary18", "fin_val124"):
        key = "canary18_files" if panel_name == "fin_canary18" else "val_files"
        info = panels["finauditing_files"][key]
        return {
            "benchmark": "dcc_files",
            "dataset_source": f"finauditing-{key}",
            "dataset_plugins": ["dcc_harness.preprocessing.native:make_file_plugin"],
            "public_tasks": info["public_tasks"],
            "eval_tasks": info["public_tasks"],
            "dcc_bundle": info["evaluation_bundle"],
            "max_actions": 16,
            "timeout": 2400,
        }
    if panel_name in ("nba_canary12", "nba_dev36"):
        key = "canary12_inline" if panel_name == "nba_canary12" else "dev_inline"
        info = panels["rulearena_nba"][key]
        return {
            "benchmark": "dcc_inline",
            "dataset_source": f"rulearena-nba-{key}",
            "dataset_plugins": ["dcc_harness.preprocessing.native:make_inline_plugin"],
            "public_tasks": info["public_tasks"],
            "eval_tasks": info["public_tasks"],
            "dcc_bundle": info["evaluation_bundle"],
            "max_actions": 14,
            "timeout": 2400,
        }
    raise ValueError(f"Unknown panel_name: {panel_name}")


def write_eval_options(spec: dict, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    bench = spec["benchmark"]
    if bench == "clause":
        opts = {
            "clause": {
                "resource_root": "/home/qiuzh/work/sp-research/dcc/resources",
                "device": "cpu",
                "batch_size": 8,
                "without_bert": True,
            }
        }
    elif bench == "dcc_files":
        opts = {
            "dcc_files": {
                "bundle": spec["dcc_bundle"],
                "datasets": {
                    "finauditing_finmr": {
                        "judge": {
                            "api": "chat",
                            "base_url": "https://api.deepseek.com/v1",
                            "model": "deepseek-flash",
                            "api_key_env": "DCC_JUDGE_API_KEY",
                            "thinking": "disabled",
                        }
                    }
                },
            }
        }
    elif bench == "dcc_inline":
        opts = {
            "dcc_inline": {
                "bundle": spec["dcc_bundle"],
                "datasets": {"rulearena_nba": {}},
            }
        }
    else:
        raise ValueError(bench)
    out_path.write_text(json.dumps(opts, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out_path


def build_infer_cmd(
    *,
    mode: str,
    tasks_path: Path,
    infer_dir: Path,
    spec: dict,
    prof: dict,
    seed: int,
) -> list[str]:
    if mode == "single_react":
        cmd = [
            str(RUNTIME_PY),
            "-B",
            str(HARNESS_ROOT / "run_single_agent_react.py"),
            "--config",
            str(HARNESS_ROOT / "clasp_benchmarks.yaml"),
            "--tasks",
            str(tasks_path),
            "--benchmark",
            spec["benchmark"],
            "--dataset-source",
            spec["dataset_source"],
            "--run-dir",
            str(infer_dir),
            "--base-url",
            prof["base_url"],
            "--model",
            prof["model"],
            "--max-tokens",
            str(prof["max_tokens"]),
            "--timeout",
            str(spec["timeout"]),
            "--seed",
            str(seed),
        ]
        for dp in spec["dataset_plugins"]:
            cmd.extend(["--dataset-plugin", dp])
        if prof["thinking"]:
            cmd.extend(["--thinking", prof["thinking"]])
        if prof["recover_qwen"]:
            cmd.append("--recover-qwen-tool-calls")
        return cmd

    cfg_file = HARNESS_ROOT / ("clasp_benchmarks_mono.yaml" if mode == "sp2_closed_mono" else "clasp_benchmarks.yaml")
    cmd = [
        str(RUNTIME_PY),
        "-B",
        "scripts/infer_sp_benchmarks.py",
        "--config",
        str(cfg_file),
        "--tasks",
        str(tasks_path),
        "--dataset-source",
        spec["dataset_source"],
        "--benchmark",
        spec["benchmark"],
        "--run-dir",
        str(infer_dir),
        "--base-url",
        prof["base_url"],
        "--model",
        prof["model"],
        "--temperature",
        "0.0",
        "--top-p",
        "1.0",
        "--seed",
        str(seed),
        "--max-tokens",
        str(prof["max_tokens"]),
        "--max-actions",
        str(spec["max_actions"]),
        "--timeout",
        str(spec["timeout"]),
        "--central-timeout",
        "240",
        "--central-retry-timeout",
        "240",
        "--dedup-duplicate-query",
    ]
    for dp in spec["dataset_plugins"]:
        cmd.extend(["--dataset-plugin", dp])
    if prof.get("researcher_model"):
        cmd.extend(["--researcher-model", str(prof["researcher_model"])])
    if prof.get("coder_model"):
        cmd.extend(["--coder-model", str(prof["coder_model"])])
    if prof.get("reporter_model"):
        cmd.extend(["--reporter-model", str(prof["reporter_model"])])
    if prof["thinking"]:
        cmd.extend(["--thinking", prof["thinking"]])
    if prof["recover_qwen"]:
        cmd.append("--recover-qwen-tool-calls")
    if mode == "sp2_closed":
        cmd.extend([
            "--enable-post-read-verification",
            "--max-post-read-verifications",
            "2",
            "--skip-empty-memory-preflight",
        ])
    elif mode == "sp2_closed_mono":
        cmd.extend([
            "--enable-post-read-verification",
            "--monotonic-post-read-fallback",
            "--max-post-read-verifications",
            "2",
            "--skip-empty-memory-preflight",
        ])
    elif mode != "sp2_open":
        raise ValueError(f"Unsupported SP2 mode: {mode}")

    if (infer_dir / "manifest.json").exists():
        cmd.append("--resume")
    return cmd


def run_sharded_inference(
    *,
    arm_dir: Path,
    infer_dir: Path,
    spec: dict,
    prof: dict,
    mode: str,
    seed: int,
    workers: int,
    env: dict[str, str],
) -> int:
    src_tasks_path = Path(spec["public_tasks"])
    raw_lines = [line for line in src_tasks_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ordered_ids = [json.loads(line)["id"] for line in raw_lines]
    actual_workers = max(1, min(workers, len(raw_lines)))

    if actual_workers == 1:
        cmd = build_infer_cmd(
            mode=mode,
            tasks_path=src_tasks_path,
            infer_dir=infer_dir,
            spec=spec,
            prof=prof,
            seed=seed,
        )
        return subprocess.run(cmd, cwd=REPO_ROOT, env=env).returncode

    # Check if already complete in merged infer_dir
    if (infer_dir / "manifest.json").exists() and (infer_dir / "predictions.jsonl").exists():
        existing_preds = [
            json.loads(line)
            for line in (infer_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if len(existing_preds) == len(ordered_ids) and all(r.get("status") == "completed" for r in existing_preds):
            print(f"[phase0] Merged inference already complete ({len(existing_preds)}/{len(ordered_ids)}); skipping.", flush=True)
            return 0

    shards_root = arm_dir / "shards"
    src_public_dir = src_tasks_path.parent
    procs: list[tuple[int, Path, list[int], subprocess.Popen, object]] = []

    for k in range(actual_workers):
        global_indices = list(range(k, len(raw_lines), actual_workers))
        shard_lines = [raw_lines[idx] for idx in global_indices]
        shard_dir = shards_root / f"shard_{k:02d}"
        shard_pub_dir = shard_dir / "public"
        shard_pub_dir.mkdir(parents=True, exist_ok=True)
        # Symlink asset directories (documents, rules, contexts) from source public dir
        for child in src_public_dir.iterdir():
            if child.name == src_tasks_path.name:
                continue
            dst_link = shard_pub_dir / child.name
            if not (dst_link.exists() or dst_link.is_symlink()):
                dst_link.symlink_to(child.resolve())
        shard_tasks_path = shard_pub_dir / "tasks.jsonl"
        shard_tasks_path.write_text("\n".join(shard_lines) + "\n", encoding="utf-8")

        shard_infer_dir = shard_dir / "inference"
        cmd = build_infer_cmd(
            mode=mode,
            tasks_path=shard_tasks_path,
            infer_dir=shard_infer_dir,
            spec=spec,
            prof=prof,
            seed=seed,
        )
        log_f = (shard_dir / "worker.log").open("a", encoding="utf-8")
        p = subprocess.Popen(cmd, cwd=REPO_ROOT, env=env, stdout=log_f, stderr=subprocess.STDOUT)
        procs.append((k, shard_infer_dir, global_indices, p, log_f))

    exit_codes = []
    for k, _sdir, _gidx, p, log_f in procs:
        rc = p.wait()
        log_f.close()
        exit_codes.append(rc)
        print(f"[phase0] Shard {k:02d}/{actual_workers:02d} exited with {rc}", flush=True)

    # Merge shard manifests, predictions, attempts, and report into infer_dir
    infer_dir.mkdir(parents=True, exist_ok=True)
    merged_attempts = infer_dir / "attempts"
    merged_attempts.mkdir(parents=True, exist_ok=True)

    template_manifest = None
    task_inputs_by_id: dict[str, dict] = {}
    preds_by_id: dict[str, dict] = {}

    for k, shard_infer_dir, global_indices, _p, _lf in procs:
        sm_path = shard_infer_dir / "manifest.json"
        if sm_path.exists():
            sm = json.loads(sm_path.read_text(encoding="utf-8"))
            if template_manifest is None:
                template_manifest = sm
            for ti in sm.get("task_inputs") or []:
                task_inputs_by_id[ti["task_id"]] = ti
        sp_path = shard_infer_dir / "predictions.jsonl"
        if sp_path.exists():
            for line in sp_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    row = json.loads(line)
                    preds_by_id[row["task_id"]] = row
        # Symlink shard attempt dirs into merged_attempts/{global_idx:04d}
        shard_att_root = shard_infer_dir / "attempts"
        if shard_att_root.exists():
            for local_pos, g_idx in enumerate(global_indices):
                candidates = sorted(shard_att_root.glob(f"{local_pos:04d}*"))
                if candidates:
                    dst_att = merged_attempts / f"{g_idx:04d}"
                    if dst_att.exists() or dst_att.is_symlink():
                        if dst_att.is_symlink() or dst_att.is_file():
                            dst_att.unlink()
                        else:
                            shutil.rmtree(dst_att)
                    dst_att.symlink_to(candidates[-1].resolve())

    if template_manifest is None:
        raise RuntimeError(f"No shard produced manifest.json in {shards_root}")

    merged_manifest = dict(template_manifest)
    merged_manifest["task_inputs"] = [task_inputs_by_id[tid] for tid in ordered_ids if tid in task_inputs_by_id]
    merged_manifest["concurrency"] = actual_workers
    (infer_dir / "manifest.json").write_text(
        json.dumps(merged_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    ordered_preds = [preds_by_id[tid] for tid in ordered_ids if tid in preds_by_id]
    with (infer_dir / "predictions.jsonl").open("w", encoding="utf-8") as f:
        for row in ordered_preds:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    completed = sum(1 for r in ordered_preds if r.get("status") == "completed")
    report = {
        "protocol": merged_manifest["protocol"],
        "phase": "inference",
        "tasks": len(ordered_ids),
        "predictions": len(ordered_preds),
        "completed": completed,
        "prediction_coverage": len(ordered_preds) / len(ordered_ids) if ordered_ids else 0.0,
        "completion_rate": completed / len(ordered_ids) if ordered_ids else 0.0,
        "status_counts": dict(Counter(r.get("status", "unknown") for r in ordered_preds)),
        "delivery_sources": dict(
            Counter(r.get("delivery_source", "legacy_finish") for r in ordered_preds if r.get("status") == "completed")
        ),
        "complete_split": completed == len(ordered_ids) and len(ordered_preds) == len(ordered_ids),
        "dataset_source": spec["dataset_source"],
        "concurrency": actual_workers,
        "run_dir": str(infer_dir),
    }
    (infer_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if report["complete_split"] else (max(exit_codes) if any(exit_codes) else 2)


def run_sp2_arm(
    *,
    suite_dir: Path,
    panel_name: str,
    model_key: str,
    mode: str,
    seed: int = 42,
    workers_override: int | None = None,
) -> dict:
    panels = load_panels()
    spec = resolve_panel_spec(panel_name, panels)
    prof = MODEL_PROFILES[model_key]
    workers = workers_override if workers_override is not None else int(prof.get("default_workers", 2))
    arm_dir = suite_dir / f"{panel_name}__{model_key}__{mode}"
    infer_dir = arm_dir / "inference"
    eval_dir = arm_dir / f"eval_{int(time.time())}"

    if prof["api_key_mode"] == "deepseek":
        wait_for_deepseek_offpeak()

    env = build_env(prof["api_key_mode"], spec["dcc_bundle"])
    print(f"[phase0] Running inference: {panel_name} | {model_key} | {mode} (workers={workers})", flush=True)
    t0 = time.time()
    infer_rc = run_sharded_inference(
        arm_dir=arm_dir,
        infer_dir=infer_dir,
        spec=spec,
        prof=prof,
        mode=mode,
        seed=seed,
        workers=workers,
        env=env,
    )
    infer_elapsed = round(time.time() - t0, 2)
    print(f"[phase0] Inference finished rc={infer_rc} in {infer_elapsed}s", flush=True)

    # Evaluate (with --allow-partial so both unconditional & conditional metrics are captured)
    if spec["benchmark"] == "dcc_files":
        wait_for_deepseek_offpeak()
    opts_path = write_eval_options(spec, arm_dir / "eval_options.json")
    eval_cmd = [
        str(RUNTIME_PY),
        "-B",
        "scripts/evaluate_sp_benchmarks.py",
        "--benchmark",
        spec["benchmark"],
        "--tasks",
        spec["eval_tasks"],
        "--run-dir",
        str(infer_dir),
        "--output-dir",
        str(eval_dir),
        "--options",
        str(opts_path),
        "--allow-partial",
    ]
    for dp in spec["dataset_plugins"]:
        eval_cmd.extend(["--dataset-plugin", dp])

    eval_proc = subprocess.run(eval_cmd, cwd=REPO_ROOT, env=env)
    infer_report = json.loads((infer_dir / "report.json").read_text(encoding="utf-8")) if (infer_dir / "report.json").exists() else {}
    eval_report = json.loads((eval_dir / "report.json").read_text(encoding="utf-8")) if (eval_dir / "report.json").exists() else {"eval_exit": eval_proc.returncode}

    record = {
        "panel": panel_name,
        "model": model_key,
        "mode": mode,
        "workers": workers,
        "infer_exit": infer_rc,
        "eval_exit": eval_proc.returncode,
        "infer_elapsed_sec": infer_elapsed,
        "inference_summary": infer_report,
        "evaluation_summary": eval_report,
    }
    (arm_dir / "latest_summary.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return record


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--suite-dir", type=Path, default=HARNESS_ROOT / "runs/phase0_20261126")
    p.add_argument("--panels", nargs="+", default=["nba_dev36", "fin_canary18", "clause_canary20"])
    p.add_argument("--models", nargs="+", default=["deepseek-flash"])
    p.add_argument("--modes", nargs="+", default=["single_react", "sp2_open", "sp2_closed"])
    p.add_argument("--workers", type=int, default=None, help="Override per-model default worker count")
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    args.suite_dir.mkdir(parents=True, exist_ok=True)
    scoreboard_name = f"scoreboard_{'_'.join(args.models)}.json"
    scoreboard_path = args.suite_dir / scoreboard_name
    scoreboard: list[dict] = json.loads(scoreboard_path.read_text(encoding="utf-8")) if scoreboard_path.exists() else []

    for panel_name in args.panels:
        for model_key in args.models:
            for mode in args.modes:
                rec = run_sp2_arm(
                    suite_dir=args.suite_dir,
                    panel_name=panel_name,
                    model_key=model_key,
                    mode=mode,
                    seed=args.seed,
                    workers_override=args.workers,
                )
                scoreboard = [
                    r for r in scoreboard
                    if not (r["panel"] == panel_name and r["model"] == model_key and r["mode"] == mode)
                ]
                scoreboard.append(rec)
                scoreboard_path.write_text(json.dumps(scoreboard, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Automatically refresh unified diagnostic report across all arms present in suite_dir
    diag_script = HARNESS_ROOT / "analyze_phase0_suite.py"
    if diag_script.exists():
        subprocess.run([str(RUNTIME_PY), "-B", str(diag_script), str(args.suite_dir)], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
