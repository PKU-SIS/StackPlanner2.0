"""Outcome-Verified Role-Separated SFT Trajectory Extractor for CLaSP (Phase 1).

Extracts standard OpenAI tool-calling SFT datasets (`messages` + `tools`) from verified SP2
closed-loop runs, strictly partitioned by agent role:
  - `central_sft.jsonl`    : Central orchestrator control turns (pre-read routing, post-read
                             verification triggers, and grounded finalization)
  - `researcher_sft.jsonl` : Auditor (`sp-researcher`) multi-turn source-reading & structured envelope
  - `coder_sft.jsonl`      : Verifier (`sp-coder`) Python arithmetic / quotation check & pruning traces

Anti-Memorization & Quality Filters:
  1. Outcome Gate: Keeps only tasks that pass official offline evaluation thresholds
     (NBA exact accuracy == 1.0; FinRE/FinMR exact match; FinSM F1 >= 0.75; CLAUSE F1 >= 0.40).
  2. Clean-Trace Gate: Drops failed/capped subagent attempts (`turn_capped` / `token_capped`) so
     student adapters only imitate clean, complete multi-turn execution.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

HARNESS_ROOT = Path("/data/pkuiti/qiuzh/harness-sft")
REPO_ROOT = Path(
    sys.argv[sys.argv.index("--repo-root") + 1]
    if "--repo-root" in sys.argv
    else str(HARNESS_ROOT / "repo/StackPlanner2.0-mono")
)
if REPO_ROOT.exists():
    sys.path.insert(0, str(REPO_ROOT))
    sys.path.insert(0, str(REPO_ROOT / "backend/packages/harness"))


def get_central_tool_schemas() -> list[dict]:
    try:
        from langchain_core.utils.function_calling import convert_to_openai_tool
        from deerflow.sp.agent_tools import build_sp_control_tools

        return [
            convert_to_openai_tool(t)
            for t in build_sp_control_tools()
            if t.name not in {"sp_ask_human", "sp_recall_memory"}
        ]
    except Exception:
        return []


def load_passed_task_ids(eval_dir: Path, *, clause_min_f1: float = 0.40, finsm_min_f1: float = 0.75) -> set[str]:
    scores_path = eval_dir / "scores.jsonl"
    if not scores_path.exists():
        raise FileNotFoundError(f"Missing scores.jsonl in {eval_dir}")
    passed: set[str] = set()
    for line in scores_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("status") != "scored":
            continue
        tid = row["task_id"]
        bench = row.get("benchmark")
        metrics = row.get("metrics") or {}
        if bench == "dcc_inline":
            if float(metrics.get("accuracy") or 0.0) >= 1.0:
                passed.add(tid)
        elif bench == "dcc_files":
            # FinRE: accuracy == 1.0; FinMR: judge_label == 'A' (Accurate); FinSM: set F1
            if metrics.get("accuracy") == 1.0 or metrics.get("judge_label") in ("A", "correct", "Correct", 1, True):
                passed.add(tid)
            elif "gold_items" in metrics and "predicted_items" in metrics:
                g = set(metrics.get("gold_items") or [])
                p = set(metrics.get("predicted_items") or [])
                if not g and not p:
                    passed.add(tid)
                elif g and p:
                    tp = len(g & p)
                    f1 = (2 * tp) / (len(g) + len(p))
                    if f1 >= finsm_min_f1:
                        passed.add(tid)
        elif bench == "clause":
            gt = int(metrics.get("ground_truth") or 0)
            pred = int(metrics.get("predictions") or 0)
            fn = int(metrics.get("FN") or 0)
            fp = int(metrics.get("FP") or 0)
            if gt == 0 and pred == 0:
                passed.add(tid)
            elif gt > 0 and pred > 0:
                tp = max(0, gt - fn)
                rec = tp / gt
                prec = max(0, pred - fp) / pred
                f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
                if f1 >= clause_min_f1:
                    passed.add(tid)
    return passed


def lc_msg_to_openai(msg: dict) -> dict | None:
    mtype = msg.get("type")
    content = msg.get("content", "")
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        content = "\n".join(parts)
    content = str(content or "")

    if mtype == "system":
        return {"role": "system", "content": content}
    if mtype == "human":
        return {"role": "user", "content": content}
    if mtype == "tool":
        return {
            "role": "tool",
            "tool_call_id": str(msg.get("tool_call_id") or ""),
            "name": str(msg.get("name") or ""),
            "content": content,
        }
    if mtype == "ai":
        out: dict = {"role": "assistant", "content": content}
        tcalls = msg.get("tool_calls") or []
        if tcalls:
            out["tool_calls"] = [
                {
                    "id": str(tc.get("id") or f"call_{i}"),
                    "type": "function",
                    "function": {
                        "name": str(tc.get("name") or ""),
                        "arguments": json.dumps(tc.get("args") or {}, ensure_ascii=False),
                    },
                }
                for i, tc in enumerate(tcalls)
            ]
        return out
    return None


def convert_lc_sequence(raw_msgs: list[dict], *, skip_generated: bool = False) -> list[dict]:
    oai_msgs = []
    for m in raw_msgs:
        if not isinstance(m, dict):
            continue
        if skip_generated and (m.get("additional_kwargs") or {}).get("stackplanner_generated"):
            continue
        conv = lc_msg_to_openai(m)
        if conv is not None:
            oai_msgs.append(conv)
    return oai_msgs


def extract_central_conversation(trace_path: Path, task_id: str, benchmark: str, central_tools: list[dict]) -> dict | None:
    last_data = None
    with trace_path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                obj = json.loads(line)
                if obj.get("kind") == "values":
                    last_data = obj.get("data")
    if not isinstance(last_data, dict):
        return None
    mem = (last_data.get("sp_task_memory") or {}).get("entries") or []
    if any((e.get("metadata") or {}).get("stop_reason") in {"turn_capped", "token_capped"} for e in mem):
        return None

    oai_msgs = convert_lc_sequence(last_data.get("messages") or [], skip_generated=True)
    if not any(m["role"] == "assistant" for m in oai_msgs):
        return None

    delegates = [e for e in mem if e.get("action") == "delegate"]
    roles_used = [str((e.get("metadata") or {}).get("target_agent") or "") for e in delegates]
    return {
        "task_id": task_id,
        "benchmark": benchmark,
        "role": "central",
        "num_delegations": len(delegates),
        "roles_used": roles_used,
        "has_post_read_verification": len(delegates) >= 2,
        "tools": central_tools,
        "messages": oai_msgs,
    }


def extract_specialist_conversations(role_trace_file: Path, task_id: str, benchmark: str) -> tuple[list[dict], list[dict]]:
    researcher_rows = []
    coder_rows = []
    if not role_trace_file.exists():
        return researcher_rows, coder_rows
    for line in role_trace_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        role_name = str(rec.get("role") or "")
        oai_msgs = convert_lc_sequence(rec.get("messages") or [], skip_generated=False)
        if not any(m["role"] == "assistant" for m in oai_msgs):
            continue
        # Ensure final assistant message is non-empty text (not cut off mid-tool-call)
        last_asst = [m for m in oai_msgs if m["role"] == "assistant"][-1]
        if last_asst.get("tool_calls") or not str(last_asst.get("content") or "").strip():
            continue
        out_row = {
            "task_id": task_id,
            "benchmark": benchmark,
            "role": role_name,
            "trace_id": rec.get("trace_id"),
            "tools": rec.get("tools") or [],
            "messages": oai_msgs,
        }
        if role_name == "sp-researcher":
            researcher_rows.append(out_row)
        elif role_name == "sp-coder":
            coder_rows.append(out_row)
    return researcher_rows, coder_rows


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--infer-dir", type=Path, required=True)
    p.add_argument("--eval-dir", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--repo-root", type=Path, default=HARNESS_ROOT / "repo/StackPlanner2.0-mono")
    p.add_argument("--clause-min-f1", type=float, default=0.40)
    args = p.parse_args()

    central_tools = get_central_tool_schemas()
    passed_ids = load_passed_task_ids(args.eval_dir, clause_min_f1=args.clause_min_f1)
    preds = [
        json.loads(line)
        for line in (args.infer_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    # Index role_traces across both merged infer_dir and any shard native-state dirs
    role_trace_map: dict[str, Path] = {}
    for rt in sorted(args.infer_dir.parent.rglob("role_traces/*.jsonl")):
        role_trace_map[rt.stem] = rt

    args.out_dir.mkdir(parents=True, exist_ok=True)
    central_rows, researcher_rows, coder_rows = [], [], []
    stats = Counter()

    for idx, pred in enumerate(preds):
        tid = pred["task_id"]
        stats["total_predictions"] += 1
        if tid not in passed_ids:
            stats["rejected_by_eval"] += 1
            continue
        att_candidates = sorted((args.infer_dir / "attempts").glob(f"{idx:04d}*"))
        if not att_candidates:
            stats["missing_trace"] += 1
            continue
        trace_p = att_candidates[-1] / "trace.jsonl"
        if not trace_p.exists():
            stats["missing_trace"] += 1
            continue
        c_row = extract_central_conversation(trace_p, tid, pred["benchmark"], central_tools)
        if c_row is not None:
            central_rows.append(c_row)
            stats["kept_central"] += 1
            if c_row["has_post_read_verification"]:
                stats["kept_closed_loop_multi_step"] += 1
        else:
            stats["rejected_dirty_central"] += 1

        thread_id = str(pred.get("thread_id") or "")
        if thread_id in role_trace_map:
            r_list, k_list = extract_specialist_conversations(role_trace_map[thread_id], tid, pred["benchmark"])
            researcher_rows.extend(r_list)
            coder_rows.extend(k_list)
            stats["kept_researcher"] += len(r_list)
            stats["kept_coder"] += len(k_list)

    for fname, data in [
        ("central_sft.jsonl", central_rows),
        ("researcher_sft.jsonl", researcher_rows),
        ("coder_sft.jsonl", coder_rows),
    ]:
        with (args.out_dir / fname).open("w", encoding="utf-8") as f:
            for r in data:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    summary = {
        "infer_dir": str(args.infer_dir),
        "eval_dir": str(args.eval_dir),
        "passed_eval_count": len(passed_ids),
        "stats": dict(stats),
    }
    (args.out_dir / "extraction_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
