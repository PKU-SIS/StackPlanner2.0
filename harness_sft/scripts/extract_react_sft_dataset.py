"""Outcome-Verified Single-Agent ReAct SFT Extractor (CoA Baseline for CLaSP).

Extracts verified multi-turn tool-calling trajectories (`messages` + `tools`) from
`run_single_agent_react.py` runs that pass official `evaluate_sp_benchmarks.py`,
enabling a strict matched-backbone comparison between:
  - `B1_react_sft`    : Single-Agent ReAct SFT (no multi-agent harness, CoA-style)
  - `M11_clasp_co_sft`: Multi-Role Closed-Loop Harness SFT (CLaSP)
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from extract_role_sft_dataset import convert_lc_sequence, load_passed_task_ids

HARNESS_ROOT = Path("/data/pkuiti/qiuzh/harness-sft")
REPO_ROOT = HARNESS_ROOT / "repo/StackPlanner2.0-mono"
if REPO_ROOT.exists():
    sys.path.insert(0, str(REPO_ROOT))
    sys.path.insert(0, str(REPO_ROOT / "backend/packages/harness"))


def get_sandbox_tool_schemas(benchmark: str) -> list[dict]:
    try:
        from langchain_core.utils.function_calling import convert_to_openai_tool
        from dcc_harness.evaluation.benchmark_runner import Settings, effective_app
        from deerflow.config.app_config import set_app_config
        from deerflow.tools import get_available_tools

        plugins = ()
        if benchmark == "dcc_inline":
            plugins = ("dcc_harness.preprocessing.native:make_inline_plugin",)
        elif benchmark == "dcc_files":
            plugins = ("dcc_harness.preprocessing.native:make_file_plugin",)
        s = Settings(
            config=str(HARNESS_ROOT / "clasp_benchmarks.yaml"),
            base_url="http://127.0.0.1:8000/v1",
            model="dummy",
            dataset_plugins=plugins,
        )
        app = effective_app(s, benchmark)
        set_app_config(app)
        tools = get_available_tools(model_name=app.models[0].name, subagent_enabled=False)
        return [convert_to_openai_tool(t) for t in tools]
    except Exception:
        return []


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--infer-dir", type=Path, required=True)
    p.add_argument("--eval-dir", type=Path, required=True)
    p.add_argument("--out-jsonl", type=Path, required=True)
    args = p.parse_args()

    passed_ids = load_passed_task_ids(args.eval_dir)
    preds = [
        json.loads(line)
        for line in (args.infer_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    tool_cache: dict[str, list[dict]] = {}
    rows = []
    stats = Counter()

    for idx, pred in enumerate(preds):
        tid = pred["task_id"]
        stats["total"] += 1
        if tid not in passed_ids:
            stats["rejected_eval"] += 1
            continue
        cands = sorted((args.infer_dir / "attempts").glob(f"{idx:04d}*"))
        if not cands or not (cands[-1] / "trace.jsonl").exists():
            stats["missing_trace"] += 1
            continue
        last_data = None
        with (cands[-1] / "trace.jsonl").open("r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    obj = json.loads(line)
                    if obj.get("kind") == "values":
                        last_data = obj.get("data")
        if not isinstance(last_data, dict):
            continue
        oai_msgs = convert_lc_sequence(last_data.get("messages") or [], skip_generated=False)
        if not any(m["role"] == "assistant" for m in oai_msgs):
            continue
        bench = pred["benchmark"]
        if bench not in tool_cache:
            tool_cache[bench] = get_sandbox_tool_schemas(bench)
        rows.append({
            "task_id": tid,
            "benchmark": bench,
            "role": "single_react",
            "tools": tool_cache[bench],
            "messages": oai_msgs,
        })
        stats["kept"] += 1

    args.out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    with args.out_jsonl.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(json.dumps({"out": str(args.out_jsonl), "stats": dict(stats)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
