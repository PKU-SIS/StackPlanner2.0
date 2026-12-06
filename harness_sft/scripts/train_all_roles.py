"""Sequential 3-Role LoRA Training Launcher for CLaSP (Central, Researcher, Coder).

Trains all three role-specialized LoRA adapters from `datasets/role_sft_v1` onto a
target output root (e.g. `/mnt/nas/qiuzh_clasp/loras_4b` or `loras_9b`), logging
per-adapter loss curves and wall-clock training times.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HARNESS_ROOT = Path("/data/pkuiti/qiuzh/harness-sft")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base-model", type=Path, default=Path("/home/qiuzh/work/models/Qwen/Qwen3.5-4B"))
    p.add_argument("--sft-dir", type=Path, default=HARNESS_ROOT / "datasets/role_sft_v1")
    p.add_argument("--out-root", type=Path, default=Path("/mnt/nas/qiuzh_clasp/loras_4b"))
    p.add_argument("--roles", nargs="+", default=["central", "researcher", "coder"])
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--lora-alpha", type=int, default=32)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    role_specs = {
        "central": {
            "jsonl": args.sft_dir / "central_sft.jsonl",
            "epochs": 3,
            "lr": 1.5e-4,
            "max_seq_len": 16384,
            "grad_accum": 8,
        },
        "researcher": {
            "jsonl": args.sft_dir / "researcher_sft.jsonl",
            "epochs": 2,
            "lr": 1.2e-4,
            "max_seq_len": 18432,
            "grad_accum": 8,
        },
        "coder": {
            "jsonl": args.sft_dir / "coder_sft.jsonl",
            "epochs": 2,
            "lr": 1.2e-4,
            "max_seq_len": 18432,
            "grad_accum": 8,
        },
        "react": {
            "jsonl": args.sft_dir / "react_sft.jsonl",
            "epochs": 2,
            "lr": 1.2e-4,
            "max_seq_len": 18432,
            "grad_accum": 8,
        },
    }

    args.out_root.mkdir(parents=True, exist_ok=True)
    manifest = {}

    for role in args.roles:
        spec = role_specs[role]
        adapter_dir = args.out_root / f"{role}-lora"
        if (adapter_dir / "adapter_model.safetensors").exists() and (adapter_dir / "train_summary.json").exists():
            print(f"[train_all] {role}-lora already trained at {adapter_dir}; skipping.", flush=True)
            manifest[role] = json.loads((adapter_dir / "train_summary.json").read_text(encoding="utf-8"))
            continue

        print(f"=== [train_all] Training {role}-lora from {spec['jsonl']} ===", flush=True)
        t0 = time.time()
        cmd = [
            sys.executable,
            "-B",
            str(HARNESS_ROOT / "train_role_lora.py"),
            "--base-model",
            str(args.base_model),
            "--train-jsonl",
            str(spec["jsonl"]),
            "--output-dir",
            str(adapter_dir),
            "--max-seq-len",
            str(spec["max_seq_len"]),
            "--lora-r",
            str(args.lora_r),
            "--lora-alpha",
            str(args.lora_alpha),
            "--epochs",
            str(spec["epochs"]),
            "--lr",
            str(spec["lr"]),
            "--grad-accum",
            str(spec["grad_accum"]),
            "--seed",
            str(args.seed),
        ]
        subprocess.run(cmd, check=True)
        elapsed = round(time.time() - t0, 2)
        tsum = json.loads((adapter_dir / "train_summary.json").read_text(encoding="utf-8"))
        tsum["wall_sec"] = elapsed
        (adapter_dir / "train_summary.json").write_text(json.dumps(tsum, indent=2) + "\n", encoding="utf-8")
        manifest[role] = tsum
        print(f"=== [train_all] Finished {role}-lora in {elapsed}s (final_loss={tsum.get('final_loss')}) ===", flush=True)

    (args.out_root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
