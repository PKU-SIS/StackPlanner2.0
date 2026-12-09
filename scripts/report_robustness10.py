"""Run frozen report robustness cases through the local Gateway, once each."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / "backend/.venv/bin/python"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--case")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    frozen = args.output / "manifest.json"
    if frozen.exists() and frozen.read_bytes() != args.manifest.read_bytes():
        raise ValueError("manifest changed within a trial")
    frozen.write_bytes(args.manifest.read_bytes())
    for case in manifest["cases"]:
        if args.case and case["id"] != args.case:
            continue
        target = args.output / case["id"]
        if target.exists():
            raise FileExistsError(target)
        query_path = args.output / f"{case['id']}.txt"
        query_path.write_text(case["query"] + "\n")
        if case["kind"] == "followup":
            command = [
                str(PYTHON), str(ROOT / "scripts/report_hardfix_retest.py"),
                "--source-thread", case["source_thread"],
                "--through", str(case["through"]),
                "--query-file", str(query_path),
                "--result-dir", str(target),
                "--model", manifest["model"],
            ]
        else:
            command = [
                str(PYTHON), str(ROOT / "scripts/report_robustness10_first.py"),
                "--query-file", str(query_path),
                "--result-dir", str(target),
                "--model", manifest["model"],
            ]
        print(json.dumps({"case": case["id"], "query_sha256": hashlib.sha256(case["query"].encode()).hexdigest(), "status": "starting"}), flush=True)
        completed = subprocess.run(command, cwd=ROOT, check=False)
        if completed.returncode == 0:
            subprocess.run([str(PYTHON), str(ROOT / "scripts/report_experience_trace.py"), str(target)], cwd=ROOT, check=False)
            if case["kind"] == "followup":
                subprocess.run([str(PYTHON), str(ROOT / "scripts/report_experience_audit.py"), str(target)], cwd=ROOT, check=False)
        print(json.dumps({"case": case["id"], "exit_code": completed.returncode}), flush=True)


if __name__ == "__main__":
    main()
