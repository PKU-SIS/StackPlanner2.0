"""Rich Behavioral & Metric Analyzer for Phase 0 / Phase 1 Harness-SFT Suites.

Inspects inference traces (`attempts/*/trace.jsonl` & `predictions.jsonl`) alongside
official offline evaluation outputs (`eval_*/report.json` & `scores.jsonl`) to produce:
  1. Unconditional & conditional benchmark metrics (CLAUSE Miss/Extra/F1/ROUGE/METEOR,
     FinAuditing FinRE/FinMR/FinSM, RuleArena-NBA overall + tier-0/1/2 accuracy).
  2. Multi-agent harness dynamics: Central step counts, delegation counts, role usage
     (researcher / coder / perception / reporter), post-read verification trigger rate,
     and failure-mode breakdown.
  3. Clean Markdown & JSON summary tables for paper tables and ablations.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path


def extract_trace_stats(infer_dir: Path) -> dict:
    preds_path = infer_dir / "predictions.jsonl"
    rows = [
        json.loads(line)
        for line in preds_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ] if preds_path.exists() else []

    status_counts = Counter(r.get("status", "unknown") for r in rows)
    elapsed = [float(r["elapsed_seconds"]) for r in rows if isinstance(r.get("elapsed_seconds"), (int, float))]
    native_iters = [int(r["native_iterations"]) for r in rows if isinstance(r.get("native_iterations"), int)]

    delegations_per_task: list[int] = []
    post_read_verif_tasks = 0
    coder_verif_tasks = 0
    role_counter: Counter[str] = Counter()
    react_tool_calls_per_task: list[int] = []

    for att_trace in sorted((infer_dir / "attempts").glob("*/trace.jsonl")) if (infer_dir / "attempts").exists() else []:
        last_data = None
        with att_trace.open("r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    obj = json.loads(line)
                    if obj.get("kind") == "values":
                        last_data = obj.get("data")
        if not isinstance(last_data, dict):
            continue
        mem = (last_data.get("sp_task_memory") or {}).get("entries") or []
        if mem:
            delegates = [e for e in mem if e.get("action") == "delegate"]
            delegations_per_task.append(len(delegates))
            first_complete_idx = None
            for idx, e in enumerate(mem):
                if e.get("action") == "delegate":
                    role_counter[str((e.get("metadata") or {}).get("target_agent") or "unknown")] += 1
                if (
                    first_complete_idx is None
                    and e.get("action") == "observe"
                    and (e.get("metadata") or {}).get("completion_status") == "complete"
                ):
                    first_complete_idx = idx
            if first_complete_idx is not None:
                post_delegates = [
                    e for e in mem[first_complete_idx + 1 :] if e.get("action") == "delegate"
                ]
                if post_delegates:
                    post_read_verif_tasks += 1
                    if any((e.get("metadata") or {}).get("target_agent") == "coder" for e in post_delegates):
                        coder_verif_tasks += 1
        else:
            # Single-agent ReAct trace: count tool messages
            msgs = last_data.get("messages") or []
            tcalls = sum(1 for m in msgs if isinstance(m, dict) and m.get("type") == "tool")
            react_tool_calls_per_task.append(tcalls)

    n_traced = len(delegations_per_task)
    return {
        "tasks_predicted": len(rows),
        "completed": status_counts.get("completed", 0),
        "status_counts": dict(status_counts),
        "mean_sec": round(statistics.mean(elapsed), 2) if elapsed else None,
        "median_iters": round(statistics.median(native_iters), 2) if native_iters else None,
        "mean_delegations": round(statistics.mean(delegations_per_task), 2) if delegations_per_task else None,
        "post_read_verif_rate": round(post_read_verif_tasks / n_traced, 4) if n_traced else None,
        "coder_verif_rate": round(coder_verif_tasks / n_traced, 4) if n_traced else None,
        "role_counts": dict(role_counter),
        "mean_react_tools": round(statistics.mean(react_tool_calls_per_task), 2) if react_tool_calls_per_task else None,
    }


def extract_eval_metrics(eval_dir: Path) -> dict:
    rep_path = eval_dir / "report.json"
    if not rep_path.exists():
        return {"error": "missing eval report.json"}
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    benches = rep.get("benchmarks") or {}
    out: dict = {"scored_tasks": 0, "expected_tasks": rep.get("expected_tasks", 0)}

    if "clause" in benches:
        b = benches["clause"]
        out["scored_tasks"] = b.get("scored_tasks", 0)
        agg = b.get("aggregate") or {}
        by_src = agg.get("by_source_category") or {}
        tot_gt = tot_pred = tot_fn = tot_fp = 0
        r_l_vals = []
        met_vals = []
        for src_dict in by_src.values():
            for cat_dict in (src_dict or {}).values():
                tot_gt += int(cat_dict.get("ground_truth") or 0)
                tot_pred += int(cat_dict.get("predictions") or 0)
                tot_fn += int(cat_dict.get("FN") or 0)
                tot_fp += int(cat_dict.get("FP") or 0)
                ts = cat_dict.get("text_scores") or {}
                docs = int(cat_dict.get("text_score_documents") or 0)
                if "rouge-l" in ts and docs > 0:
                    r_l_vals.extend([float(ts["rouge-l"])] * docs)
                if "meteor" in ts and docs > 0:
                    met_vals.extend([float(ts["meteor"])] * docs)
        tp = max(0, tot_gt - tot_fn)
        recall = tp / tot_gt if tot_gt else None
        miss = tot_fn / tot_gt if tot_gt else None
        extra = tot_fp / tot_pred if tot_pred else None
        prec = (tot_pred - tot_fp) / tot_pred if tot_pred else None
        f1 = (2 * prec * recall / (prec + recall)) if (prec and recall and (prec + recall) > 0) else 0.0
        out.update({
            "micro_recall": round(recall, 4) if recall is not None else None,
            "micro_precision": round(prec, 4) if prec is not None else None,
            "micro_f1": round(f1, 4) if f1 is not None else None,
            "micro_miss": round(miss, 4) if miss is not None else None,
            "micro_extra": round(extra, 4) if extra is not None else None,
            "rouge_l": round(statistics.mean(r_l_vals), 4) if r_l_vals else None,
            "meteor": round(statistics.mean(met_vals), 4) if met_vals else None,
            "gt_items": tot_gt,
            "pred_items": tot_pred,
        })
    elif "dcc_inline" in benches:
        b = benches["dcc_inline"]
        out["scored_tasks"] = b.get("scored_tasks", 0)
        ds = ((b.get("aggregate") or {}).get("datasets") or {}).get("rulearena_nba") or {}
        out["accuracy_scored"] = ds.get("accuracy")
        exp = int(b.get("expected_tasks") or 0)
        sc = int(b.get("scored_tasks") or 0)
        if ds.get("accuracy") is not None and exp > 0:
            out["accuracy_uncond"] = round(float(ds["accuracy"]) * sc / exp, 4)
        scores_p = eval_dir / "scores.jsonl"
        if scores_p.exists():
            by_tier: dict[str, list[float]] = defaultdict(list)
            for line in scores_p.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                s = json.loads(line)
                tid = str(s.get("task_id") or "")
                tier = "comp0" if "comp0" in tid else ("comp1" if "comp1" in tid else ("comp2" if "comp2" in tid else "other"))
                acc = float((s.get("metrics") or {}).get("accuracy") or 0.0) if s.get("status") == "scored" else 0.0
                by_tier[tier].append(acc)
            out["by_tier_uncond"] = {k: round(sum(v) / len(v), 4) for k, v in sorted(by_tier.items()) if v}
    elif "dcc_files" in benches:
        b = benches["dcc_files"]
        out["scored_tasks"] = b.get("scored_tasks", 0)
        datasets = ((b.get("aggregate") or {}).get("datasets") or {})
        sub_summary = {}
        for dname, dval in datasets.items():
            om = dval.get("official_metrics") or {}
            if "finre" in dname:
                sub_summary["finre"] = {
                    "macro_f1": om.get("macro_f1"),
                    "weighted_f1": om.get("weighted_f1"),
                    "acc": om.get("accuracy"),
                    "n": dval.get("evaluated_samples"),
                }
            elif "finmr" in dname:
                sub_summary["finmr"] = {
                    "acc_pct": om.get("ACC(%)"),
                    "ext_err_pct": om.get("Extraction error rate(%)"),
                    "calc_err_pct": om.get("Calculating error rate(%)"),
                    "n": dval.get("evaluated_samples"),
                }
            elif "finsm" in dname:
                mv = dval.get("metric_values") or om

                def _pick(d: dict, *keys: str):
                    for k in keys:
                        if k in d and d[k] is not None:
                            return d[k]
                    return None

                sub_summary["finsm"] = {
                    "f1@1_pct": _pick(mv, "Macro-F1@1", "macro_f1@1"),
                    "f1@5_pct": _pick(mv, "Macro-F1@5", "macro_f1@5"),
                    "hit@1_pct": _pick(mv, "HR@1", "HitRate@1", "hit_rate@1"),
                    "n": dval.get("n") if dval.get("n") is not None else dval.get("evaluated_samples"),
                }
        out["subtasks"] = sub_summary
    return out


def analyze_suite(suite_dir: Path) -> list[dict]:
    rows = []
    for arm_dir in sorted(suite_dir.iterdir()):
        if not arm_dir.is_dir() or "__" not in arm_dir.name:
            continue
        parts = arm_dir.name.split("__")
        if len(parts) != 3:
            continue
        panel, model, mode = parts
        infer_dir = arm_dir / "inference"
        eval_dirs = sorted([d for d in arm_dir.glob("eval_*") if d.is_dir()], key=lambda p: p.stat().st_mtime)
        latest_eval = eval_dirs[-1] if eval_dirs else (arm_dir / "eval")
        t_stats = extract_trace_stats(infer_dir)
        e_stats = extract_eval_metrics(latest_eval)
        rows.append({
            "panel": panel,
            "model": model,
            "mode": mode,
            "trace": t_stats,
            "metrics": e_stats,
        })
    return rows


def render_markdown(rows: list[dict]) -> str:
    lines = ["# Phase 0 Suite Diagnostic Summary\n"]
    lines.append("| Panel | Model | Mode | Done/Exp | Verif% (Coder%) | Mean Deleg | Mean Sec | Key Metrics |")
    lines.append("|---|---|---|---:|---:|---:|---:|---|")
    for r in rows:
        t = r["trace"]
        m = r["metrics"]
        exp = m.get("expected_tasks") or t.get("tasks_predicted") or 0
        done = t.get("completed", 0)
        verif_str = (
            f"{t['post_read_verif_rate']*100:.0f}% ({(t['coder_verif_rate'] or 0)*100:.0f}%)"
            if t.get("post_read_verif_rate") is not None
            else "-"
        )
        deleg_str = f"{t['mean_delegations']:.2f}" if t.get("mean_delegations") is not None else f"tools:{t.get('mean_react_tools') or '-'}"
        sec_str = f"{t['mean_sec']:.1f}s" if t.get("mean_sec") is not None else "-"
        if "micro_f1" in m:
            metric_str = f"F1={m['micro_f1']} (Miss={m['micro_miss']}, Extra={m['micro_extra']}, RL={m['rouge_l']})"
        elif "accuracy_uncond" in m:
            metric_str = f"Acc={m['accuracy_uncond']} {m.get('by_tier_uncond', {})}"
        elif "subtasks" in m:
            parts = []
            for k, d in m["subtasks"].items():
                clean_d = {kk: (round(vv, 4) if isinstance(vv, float) else vv) for kk, vv in d.items() if vv is not None}
                parts.append(f"{k}:{clean_d}")
            metric_str = "; ".join(parts)
        else:
            metric_str = str(m)
        lines.append(f"| `{r['panel']}` | `{r['model']}` | `{r['mode']}` | {done}/{exp} | {verif_str} | {deleg_str} | {sec_str} | {metric_str} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("suite_dir", type=Path)
    p.add_argument("--out-md", type=Path, default=None)
    p.add_argument("--out-json", type=Path, default=None)
    args = p.parse_args()

    rows = analyze_suite(args.suite_dir)
    md = render_markdown(rows)
    print(md)
    out_json = args.out_json or (args.suite_dir / "diagnostic_report.json")
    out_md = args.out_md or (args.suite_dir / "diagnostic_report.md")
    out_json.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    out_md.write_text(md, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
