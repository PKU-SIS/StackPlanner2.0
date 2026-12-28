"""Black-Box Interface Call Record -> TITO + Session Token Prefix-Tree SFT Builder.

Constructs context-aligned, token-exact SFT training samples from black-box SP2
gateway logs (`attempts/*/interface_calls.jsonl`) without inspecting or assuming
any internal harness middleware logic:

  1. Outcome Gate: Retains only rollouts whose final harness delivery passes the
     official benchmark evaluation (`nba_train137` exact match; `fin_train240`
     FinRE exact / FinMR accurate / FinSM F1 >= 0.75).
  2. Clean Subagent Session Gate: Excludes subagent sessions that hit hard stop caps
     (`turn_capped`, `token_capped`, `loop_capped`) from Specialist trees, while
     preserving the Central session (teaching Central how to recover from imperfect
     specialist observations).
  3. TITO Alignment per Interface Call: Renders each gateway call `(C_{e,h,k}, U_{e,h,k})`
     and response `Y_{e,h,k}` through the exact target student chat template
     (`enable_thinking=False`, single merged leading system slot matching `VllmChatModel`)
     into `X_k` (Token-In) and `Z_k = X_k + Y_k`, verifying exact prefix identity
     `Z_k[:len(X_k)] == X_k`.
  4. Per-Session Token Prefix Tree: Organizes `{Z_1, ..., Z_K}` within each isolated
     session `h` into a token prefix tree:
       - Pure append-only calls (`Z_j` is an exact token prefix of `X_k` within
         `max_seq_len`) merge along a single root-to-leaf branch, supervising all
         merged output spans in one forward pass.
       - Context-rewritten or tool-switched calls (`Z_j` is NOT a prefix of `X_k`,
         e.g. updated `TaskMemoryStack`, stripped tools, or transient reminders)
         automatically branch at their longest common token prefix, supervising each
         output span once under its exact runtime context.
  5. Emits pre-tokenized datasets for clean comparison:
       - `bb_central.jsonl`    : Central-only prefix-tree samples (`Central-only`)
       - `bb_researcher.jsonl` : Auditor (`sp-researcher` / `sp-perception` / `sp-reporter`) samples
       - `bb_coder.jsonl`      : Verifier (`sp-coder`) samples
       - `bb_shared_all.jsonl` : Role-balanced Central + All Specialists (`All-agents` Path A)
"""

from __future__ import annotations

import argparse
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def merge_leading_system_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Match `VllmChatModel._merge_vllm_system_messages` byte-for-byte."""
    systems = [m for m in messages if isinstance(m, dict) and m.get("role") == "system"]
    if not systems or (len(systems) == 1 and messages[0] is systems[0]):
        return list(messages)
    merged_content = "\n\n".join(str(m.get("content") or "") for m in systems)
    return [
        {**systems[0], "role": "system", "content": merged_content},
        *[m for m in messages if isinstance(m, dict) and m.get("role") != "system"],
    ]


def normalize_wire_message(m: dict[str, Any]) -> dict[str, Any]:
    role = str(m.get("role") or "user")
    raw_c = m.get("content", "")
    if isinstance(raw_c, list):
        parts = [
            p if isinstance(p, str) else str(p.get("text", ""))
            for p in raw_c
            if isinstance(p, str) or (isinstance(p, dict) and p.get("type") == "text")
        ]
        content = "\n".join(parts)
    else:
        content = "" if raw_c is None else str(raw_c)

    out: dict[str, Any] = {"role": role, "content": content}
    if role == "assistant" and m.get("tool_calls"):
        norm_tcs = []
        for idx, tc in enumerate(m["tool_calls"]):
            fn = dict((tc or {}).get("function") or {})
            args = fn.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            if not isinstance(args, dict):
                args = {}
            fn["arguments"] = args
            norm_tcs.append(
                {
                    "id": str((tc or {}).get("id") or f"call_{idx}"),
                    "type": "function",
                    "function": fn,
                }
            )
        out["tool_calls"] = norm_tcs
    elif role == "tool":
        if m.get("tool_call_id"):
            out["tool_call_id"] = str(m["tool_call_id"])
        if m.get("name"):
            out["name"] = str(m["name"])
    return out


def render_call_tito(
    tokenizer: Any,
    request: dict[str, Any],
    response: dict[str, Any],
    max_seq_len: int,
) -> tuple[list[int], list[int], tuple[int, int]] | None:
    """Convert one gateway call `(request, response)` into `(X_ids, Z_ids, (start, end))`."""
    raw_msgs = [normalize_wire_message(m) for m in (request.get("messages") or []) if isinstance(m, dict)]
    req_msgs = merge_leading_system_messages(raw_msgs)
    if not any(m.get("role") == "user" for m in req_msgs):
        return None
    resp_msg = normalize_wire_message(response)
    if resp_msg.get("role") != "assistant":
        return None
    if not resp_msg.get("content", "").strip() and not resp_msg.get("tool_calls"):
        return None

    tools_arg = request.get("tools") or None
    try:
        x_raw = tokenizer.apply_chat_template(
            req_msgs,
            tools=tools_arg,
            tokenize=True,
            add_generation_prompt=True,
            enable_thinking=False,
        )
        z_raw = tokenizer.apply_chat_template(
            [*req_msgs, resp_msg],
            tools=tools_arg,
            tokenize=True,
            add_generation_prompt=False,
            enable_thinking=False,
        )
    except Exception:
        return None

    x_ids = list(x_raw["input_ids"]) if isinstance(x_raw, dict) or hasattr(x_raw, "input_ids") else list(x_raw)
    z_ids = list(z_raw["input_ids"]) if isinstance(z_raw, dict) or hasattr(z_raw, "input_ids") else list(z_raw)

    if len(z_ids) <= len(x_ids):
        return None
    if z_ids[: len(x_ids)] != x_ids:
        return None
    if len(x_ids) >= max_seq_len:
        return None
    if len(z_ids) > max_seq_len:
        # Truncated mid-output would teach incomplete JSON/tool calls; drop over-limit calls cleanly
        return None
    return x_ids, z_ids, (len(x_ids), len(z_ids))


def build_session_prefix_tree_samples(
    call_titos: list[tuple[int, list[int], list[int], tuple[int, int]]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Build exact Token Prefix Tree branches for one session's ordered calls.

    Args:
        call_titos: list of `(session_call_idx, x_ids, z_ids, (out_start, out_end))`
                    already bounded by `max_seq_len`.

    Returns:
        `(branch_samples, tree_stats)` where every input call's output span is
        supervised **at most once** (and **exactly once** unless identical duplicate call),
        merging pure prefix extensions onto shared root-to-leaf paths and branching
        whenever context rewrite or tool-schema change breaks prefix extension.
    """
    if not call_titos:
        return [], {"calls": 0, "branches": 0, "merged_calls": 0}

    # Deduplicate exact identical Z sequences while preserving call order
    unique_calls: list[tuple[int, list[int], list[int], tuple[int, int]]] = []
    seen_z: set[tuple[int, ...]] = set()
    for c_idx, x_ids, z_ids, span in call_titos:
        zt = tuple(z_ids)
        if zt in seen_z:
            continue
        seen_z.add(zt)
        unique_calls.append((c_idx, x_ids, z_ids, span))

    n = len(unique_calls)

    def is_strict_prefix_of_next(j: int, k: int) -> bool:
        """True iff full sequence Z_j is an exact token prefix of prompt X_k."""
        _, _, z_j, _ = unique_calls[j]
        _, x_k, z_k, _ = unique_calls[k]
        return len(z_j) <= len(x_k) and len(z_j) < len(z_k) and z_k[: len(z_j)] == z_j

    # Maximal leaves: calls `k` that are NOT a strict token prefix of any other call `m` in this session
    leaf_indices = [
        k for k in range(n) if not any(m != k and is_strict_prefix_of_next(k, m) for m in range(n))
    ]

    supervised_already: set[int] = set()
    branches: list[dict[str, Any]] = []

    for leaf_k in leaf_indices:
        _, _, z_leaf, _ = unique_calls[leaf_k]
        # All ancestor calls along this root-to-leaf token path (including leaf_k itself)
        ancestors = [j for j in range(n) if j == leaf_k or is_strict_prefix_of_next(j, leaf_k)]
        ancestors.sort(key=lambda j: len(unique_calls[j][2]))

        spans_for_branch: list[list[int]] = []
        call_ids_for_branch: list[int] = []
        for j in ancestors:
            if j in supervised_already:
                continue
            supervised_already.add(j)
            s, e = unique_calls[j][3]
            spans_for_branch.append([s, e])
            call_ids_for_branch.append(unique_calls[j][0])

        if spans_for_branch:
            branches.append(
                {
                    "input_ids": z_leaf,
                    "supervised_spans": spans_for_branch,
                    "call_indices": call_ids_for_branch,
                    "seq_len": len(z_leaf),
                    "supervised_tokens": sum(e - s for s, e in spans_for_branch),
                }
            )

    stats = {
        "calls": n,
        "branches": len(branches),
        "merged_calls": max(0, n - len(branches)),
    }
    return branches, stats


# Use the same dependency-free prefix planner as the actor when Harness-RL
# is installed. Standalone dataset builds must still work without SLIME.
try:
    import slime.agent.sp_tito as _shared_tito
except ModuleNotFoundError as exc:
    if exc.name not in {"slime", "slime.agent", "slime.agent.sp_tito"}:
        raise
    _shared_tito = None

if _shared_tito is not None:
    normalize_wire_message = _shared_tito.normalize_wire_message
    merge_leading_system_messages = _shared_tito.merge_leading_system_messages
    build_session_prefix_tree_samples = _shared_tito.build_session_prefix_tree_samples


def load_passed_tasks(eval_dir: Path, finsm_min_f1: float = 0.75) -> set[str]:
    scores_path = eval_dir / "scores.jsonl"
    passed: set[str] = set()
    for line in scores_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("status") != "scored":
            continue
        tid = str(row["task_id"])
        bench = row.get("benchmark")
        metrics = row.get("metrics") or {}
        if bench == "dcc_inline":
            if float(metrics.get("accuracy") or 0.0) >= 1.0:
                passed.add(tid)
        elif bench == "dcc_files":
            if metrics.get("accuracy") == 1.0 or metrics.get("judge_label") in ("A", "correct", "Correct", 1, True):
                passed.add(tid)
            elif "gold_items" in metrics and "predicted_items" in metrics:
                g = set(metrics.get("gold_items") or [])
                p = set(metrics.get("predicted_items") or [])
                if not g and not p:
                    passed.add(tid)
                elif g and p and (2 * len(g & p) / (len(g) + len(p))) >= finsm_min_f1:
                    passed.add(tid)
    return passed


def find_capped_action_ids(trace_path: Path) -> set[str]:
    capped: set[str] = set()
    if not trace_path.exists():
        return capped
    last_data = None
    with trace_path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                obj = json.loads(line)
                if obj.get("kind") == "values":
                    last_data = obj.get("data")
    if not isinstance(last_data, dict):
        return capped
    for entry in (last_data.get("sp_task_memory") or {}).get("entries") or []:
        md = entry.get("metadata") or {}
        if entry.get("action") == "observe" and md.get("stop_reason") in {"turn_capped", "token_capped", "loop_capped"}:
            aid = str(md.get("action_id") or "")
            if aid:
                capped.add(aid)
    return capped


def self_test() -> None:
    """Fast deterministic unit test of SessionPrefixTree merge & context-rewrite branching."""
    # Call 0: prompt [1, 2], output [3, 4] -> Z0 = [1, 2, 3, 4]
    # Call 1 (pure append): prompt [1, 2, 3, 4, 5], output [6, 7] -> Z1 = [1, 2, 3, 4, 5, 6, 7]
    # Call 2 (context rewrite in system/reminder at idx 1!): prompt [1, 99, 3, 4, 5, 6, 7, 8], output [9]
    calls = [
        (0, [1, 2], [1, 2, 3, 4], (2, 4)),
        (1, [1, 2, 3, 4, 5], [1, 2, 3, 4, 5, 6, 7], (5, 7)),
        (2, [1, 99, 3, 4, 5, 6, 7, 8], [1, 99, 3, 4, 5, 6, 7, 8, 9], (8, 9)),
    ]
    branches, st = build_session_prefix_tree_samples(calls)
    assert st == {"calls": 3, "branches": 2, "merged_calls": 1}, f"Bad stats: {st}"
    assert branches[0]["input_ids"] == [1, 2, 3, 4, 5, 6, 7]
    assert branches[0]["supervised_spans"] == [[2, 4], [5, 7]]
    assert branches[1]["input_ids"] == [1, 99, 3, 4, 5, 6, 7, 8, 9]
    assert branches[1]["supervised_spans"] == [[8, 9]]

    # Also test shared prefix with two sibling branches (Call 0 shared by Call 1a and Call 1b):
    # Call 0 must ONLY be supervised ONCE (on branch 0), NOT duplicated on branch 1!
    sibling_calls = [
        (0, [10, 11], [10, 11, 12], (2, 3)),
        (1, [10, 11, 12, 20], [10, 11, 12, 20, 21], (4, 5)),
        (2, [10, 11, 12, 30], [10, 11, 12, 30, 31], (4, 5)),
    ]
    b_sib, st_sib = build_session_prefix_tree_samples(sibling_calls)
    assert st_sib == {"calls": 3, "branches": 2, "merged_calls": 1}
    assert b_sib[0]["supervised_spans"] == [[2, 3], [4, 5]]
    assert b_sib[1]["supervised_spans"] == [[4, 5]]
    print("[PASS] SessionPrefixTree merge, rewrite-branching, and non-duplicating sibling supervision verified!")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test", action="store_true", help="Run offline prefix-tree unit tests and exit")
    p.add_argument("--suite-dirs", type=Path, nargs="+", default=[])
    p.add_argument("--student-model", type=Path, default=Path("/home/qiuzh/work/models/Qwen/Qwen3.5-4B"))
    p.add_argument("--out-dir", type=Path, default=Path("/data/pkuiti/qiuzh/harness-sft/datasets/blackbox_sft_v2"))
    p.add_argument("--max-seq-len", type=int, default=40960)
    p.add_argument("--target-central-share", type=float, default=0.35, help="Target sample share for Central in Shared-All dataset")
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()
    print("[TITO]", "shared actor prefix tree" if _shared_tito is not None else "standalone SFT prefix tree")

    if args.self_test:
        self_test()
        return 0

    from transformers import AutoTokenizer

    random.seed(args.seed)
    tokenizer = AutoTokenizer.from_pretrained(str(args.student_model), trust_remote_code=True)

    central_samples: list[dict[str, Any]] = []
    researcher_samples: list[dict[str, Any]] = []
    coder_samples: list[dict[str, Any]] = []
    global_stats: Counter[str] = Counter()
    role_tree_stats: dict[str, Counter[str]] = defaultdict(Counter)

    for sdir in args.suite_dirs:
        eval_dirs = sorted([d for d in sdir.glob("eval_*") if (d / "scores.jsonl").exists()], key=lambda x: x.stat().st_mtime)
        if not eval_dirs:
            raise FileNotFoundError(f"No eval_*/scores.jsonl found in {sdir}")
        passed_ids = load_passed_tasks(eval_dirs[-1])
        infer_dir = sdir / "inference"
        preds = [
            json.loads(ln)
            for ln in (infer_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        global_stats["total_tasks"] += len(preds)
        global_stats["passed_tasks"] += len(passed_ids)

        for idx, pred in enumerate(preds):
            tid = str(pred["task_id"])
            if tid not in passed_ids:
                continue
            att_cands = sorted((infer_dir / "attempts").glob(f"{idx:04d}*"))
            if not att_cands:
                global_stats["missing_attempt_dir"] += 1
                continue
            att_dir = att_cands[-1].resolve()
            ic_path = att_dir / "interface_calls.jsonl"
            if not ic_path.exists():
                global_stats["missing_interface_calls"] += 1
                continue

            capped_aids = find_capped_action_ids(att_dir / "trace.jsonl")
            by_session: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for ln in ic_path.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    rec = json.loads(ln)
                    by_session[str(rec["session_id"])].append(rec)

            for sid, calls in by_session.items():
                calls.sort(key=lambda r: int(r.get("session_call_index", r.get("call_index", 0))))
                role = str(calls[0].get("role") or "")
                if role.startswith("helper_"):
                    continue
                aid = str(calls[0].get("action_id") or "")
                if role != "central" and aid and aid in capped_aids:
                    global_stats["dropped_capped_subagent_sessions"] += 1
                    continue

                titos = []
                for c in calls:
                    rendered = render_call_tito(tokenizer, c["request"], c["response"], args.max_seq_len)
                    if rendered is None:
                        global_stats[f"skipped_overlen_or_bad_call_{role}"] += 1
                        continue
                    x_ids, z_ids, span = rendered
                    titos.append((int(c.get("session_call_index", 0)), x_ids, z_ids, span))

                branches, st = build_session_prefix_tree_samples(titos)
                role_tree_stats[role]["sessions"] += 1
                role_tree_stats[role]["calls"] += st["calls"]
                role_tree_stats[role]["branches"] += st["branches"]
                role_tree_stats[role]["merged_calls"] += st["merged_calls"]

                for b_idx, br in enumerate(branches):
                    item = {
                        "task_id": tid,
                        "benchmark": pred["benchmark"],
                        "session_id": sid,
                        "branch_index": b_idx,
                        "role": role,
                        **br,
                    }
                    if role == "central":
                        central_samples.append(item)
                    elif role == "sp-coder":
                        coder_samples.append(item)
                    elif role in {"sp-researcher", "sp-perception", "sp-outline", "sp-reporter"}:
                        researcher_samples.append(item)

    # Build Shared-All dataset (Path A) with role-proportion balancing so Central is not drowned out
    spec_samples = researcher_samples + coder_samples
    shared_all: list[dict[str, Any]] = list(spec_samples)
    if central_samples and spec_samples:
        # Target central share ~ args.target_central_share (e.g. 0.35 of total samples)
        desired_central = max(
            len(central_samples),
            int(round(len(spec_samples) * args.target_central_share / max(0.05, 1.0 - args.target_central_share))),
        )
        full_reps = desired_central // len(central_samples)
        rem = desired_central % len(central_samples)
        for _ in range(full_reps):
            shared_all.extend(central_samples)
        if rem > 0:
            shared_all.extend(random.sample(central_samples, rem))
    else:
        shared_all.extend(central_samples)
    random.shuffle(shared_all)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        "bb_central.jsonl": central_samples,
        "bb_researcher.jsonl": researcher_samples,
        "bb_coder.jsonl": coder_samples,
        "bb_shared_all.jsonl": shared_all,
    }
    for fname, rows in outputs.items():
        with (args.out_dir / fname).open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    summary = {
        "student_model": str(args.student_model),
        "max_seq_len": args.max_seq_len,
        "counts": {k: len(v) for k, v in outputs.items()},
        "supervised_tokens": {k: sum(int(x["supervised_tokens"]) for x in v) for k, v in outputs.items()},
        "global_stats": dict(global_stats),
        "role_tree_stats": {k: dict(v) for k, v in role_tree_stats.items()},
    }
    (args.out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
