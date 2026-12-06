"""Clean Progress & Health Reporter for Phase 1 Attribution Matrix Runs."""

from __future__ import annotations

import collections
import glob
import json
import os
import sys
from pathlib import Path


def main() -> int:
    suite_dir = Path(sys.argv[1])
    arms = sorted(suite_dir.glob("*__*"))
    done_list = []
    prog_list = []
    for p in arms:
        evals = sorted(p.glob("eval_*/report.json"))
        parts = p.name.split("__")
        tag = f"{parts[-1]}@{parts[0]}"
        if evals:
            preds_file = p / "inference/predictions.jsonl"
            cnt = collections.Counter()
            if preds_file.exists():
                for line in preds_file.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        cnt[json.loads(line).get("status", "?")] += 1
            done_list.append(f"{tag}(ok={cnt.get('completed',0)}/{sum(cnt.values())},infra={cnt.get('infrastructure_error',0)})")
        else:
            cnt = collections.Counter()
            for sf in p.glob("shards/shard_*/inference/predictions.jsonl"):
                for line in sf.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        cnt[json.loads(line).get("status", "?")] += 1
            prog_list.append(f"{tag}:{sum(cnt.values())}(ok={cnt.get('completed',0)},infra={cnt.get('infrastructure_error',0)},rt={cnt.get('runtime_error',0)})")
    print(f"done={len(done_list)} [{', '.join(done_list)}] | active=[{', '.join(prog_list)}]", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
