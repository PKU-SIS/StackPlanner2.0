"""Side-by-Side Phase 1 (Post-hoc SFT) vs Phase 2 (Black-Box TITO + Prefix-Tree SFT) Analyzer.

Compares on `nba_dev36` and `fin_canary18` (`Qwen3.5-4B`):
  - Single-Agent Baselines : `B0_react_base`, `B1_react_sft`
  - Un-trained Harness     : `M00_base_base`
  - Phase 1 Post-hoc SFT   : `M10_central_only` (v1), `M01_spec_only` (v1), `M11_clasp_co_sft` (v1)
  - Phase 2 Black-Box SFT  : `BB_Central_Only`, `BB_All_Shared` (Path A), `BB_All_RoleSep` (Path B)

Reports completion rates, exact failure-mode counts (`recovery_exhausted`, `TimeoutError`),
Coder verification rate, and unconditional/conditional task accuracy & F1.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from analyze_phase0_suite import extract_eval_metrics, extract_trace_stats


def collect_arm(suite_dir: Path, panel: str, model: str, mode: str, label: str) -> dict | None:
    arm_dir = suite_dir / f"{panel}__{model}__{mode}"
    if not arm_dir.exists():
        return None
    infer_dir = arm_dir / "inference"
    eval_dirs = sorted([d for d in arm_dir.glob("eval_*") if d.is_dir()], key=lambda p: p.stat().st_mtime)
    latest_eval = eval_dirs[-1] if eval_dirs else (arm_dir / "eval")

    t_stats = extract_trace_stats(infer_dir)
    e_stats = extract_eval_metrics(latest_eval)

    # Also count exact failure breakdown from predictions.jsonl
    preds_p = infer_dir / "predictions.jsonl"
    status_cnt = Counter()
    if preds_p.exists():
        for ln in preds_p.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                r = json.loads(ln)
                status_cnt[str(r.get("status") or "unknown")] += 1

    return {
        "panel": panel,
        "label": label,
        "mode": mode,
        "status_counts": dict(status_cnt),
        "trace": t_stats,
        "metrics": e_stats,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--phase1-dir", type=Path, default=Path("/data/pkuiti/qiuzh/harness-sft/runs/phase1_matrix_4b_20261126"))
    p.add_argument("--phase2-dir", type=Path, default=Path("/data/pkuiti/qiuzh/harness-sft/runs/phase2_bb_eval_4b_20261128"))
    p.add_argument("--model", default="Qwen3.5-4B")
    p.add_argument("--out-md", type=Path, default=None)
    p.add_argument("--out-json", type=Path, default=None)
    args = p.parse_args()

    arm_specs = [
        (args.phase1_dir, "B0_react_base", "B0: Single-ReAct (Base)"),
        (args.phase1_dir, "B1_react_sft", "B1: Single-ReAct (SFT)"),
        (args.phase1_dir, "M00_base_base", "M00: SP2 (Base + Base)"),
        (args.phase1_dir, "M10_central_only", "v1-M10: Post-hoc Central-only"),
        (args.phase1_dir, "M01_spec_only", "v1-M01: Post-hoc Spec-only"),
        (args.phase1_dir, "M11_clasp_co_sft", "v1-M11: Post-hoc RoleSep All"),
        (args.phase2_dir, "BB_Central_Only", "v2-BB-Central: BlackBox Central-only"),
        (args.phase2_dir, "BB_All_Shared", "v2-BB-Shared: BlackBox All (Shared 1-LoRA)"),
        (args.phase2_dir, "BB_All_RoleSep", "v2-BB-RoleSep: BlackBox All (Role-Sep LoRAs)"),
    ]

    all_rows = []
    md_lines = ["# Phase 2 Black-Box Prefix-Tree SFT Comparison (`Qwen3.5-4B`)\n"]

    for panel in ("nba_dev36", "fin_canary18"):
        md_lines.append(f"## Panel: `{panel}`\n")
        md_lines.append("| Method | Done/Exp | `recov_exh` | `timeout` | Coder Verif% | Mean Sec | Key Metrics |")
        md_lines.append("|---|---:|---:|---:|---:|---:|---|")
        for sdir, mode, label in arm_specs:
            rec = collect_arm(sdir, panel, args.model, mode, label)
            if rec is None:
                continue
            all_rows.append(rec)
            t = rec["trace"]
            m = rec["metrics"]
            sc = rec["status_counts"]
            exp = m.get("expected_tasks") or t.get("tasks_predicted") or 0
            done = sc.get("completed", 0)
            rec_ex = sc.get("recovery_exhausted", 0)
            infra = sc.get("infrastructure_error", 0)
            c_verif = f"{(t.get('coder_verif_rate') or 0)*100:.0f}%" if t.get("post_read_verif_rate") is not None else "-"
            sec = f"{t['mean_sec']:.1f}s" if t.get("mean_sec") is not None else "-"
            if "accuracy_uncond" in m:
                m_str = f"Uncond={m['accuracy_uncond']*100:.2f}% (Cond={(m.get('accuracy_scored') or 0)*100:.2f}%) {m.get('by_tier_uncond', {})}"
            elif "subtasks" in m:
                parts = []
                for k, d in m["subtasks"].items():
                    clean_d = {kk: (round(vv, 4) if isinstance(vv, float) else vv) for kk, vv in d.items() if vv is not None}
                    parts.append(f"{k}:{clean_d}")
                m_str = "; ".join(parts)
            else:
                m_str = str(m)
            md_lines.append(f"| **{label}** | `{done}/{exp}` | `{rec_ex}` | `{infra}` | {c_verif} | {sec} | {m_str} |")
        md_lines.append("")

    md_text = "\n".join(md_lines) + "\n"
    print(md_text)
    out_md = args.out_md or (args.phase2_dir / "comparison_report.md")
    out_json = args.out_json or (args.phase2_dir / "comparison_report.json")
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(md_text, encoding="utf-8")
    out_json.write_text(json.dumps(all_rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
