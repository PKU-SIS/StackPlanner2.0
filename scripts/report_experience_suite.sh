#!/usr/bin/env bash
# Run the five fixed report follow-up scenarios through the local Gateway.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
root=local-storage/runs/report-expanded-20261206
if [[ $# != 1 || ! $1 =~ ^[a-zA-Z0-9_-]+$ ]]; then
    echo "Usage: bash scripts/report_experience_suite.sh NEW_TRIAL_NAME" >&2
    exit 2
fi
dest="$root/$1"
mkdir "$dest" || exit 1
python=backend/.venv/bin/python
git rev-parse HEAD > "$dest/head.txt"
git diff --binary -- backend skills | sha256sum > "$dest/tracked-product-diff.sha256"
sha256sum config.yaml skills/report-multiturn/*/SKILL.md \
    backend/packages/harness/deerflow/sp/report/hooks.py "$root"/*.txt \
    scripts/report_hardfix_retest.py scripts/report_experience_{audit,trace}.py \
    scripts/report_experience_suite.sh > "$dest/files.sha256" || exit 1

run_case() {
    "$python" scripts/report_hardfix_retest.py --source-thread "$2" --through "$3" \
        --query-file "$root/$1.txt" --result-dir "$dest/$1" --model deepseek-v4-flash || return
    "$python" scripts/report_experience_audit.py "$dest/$1" > "$dest/$1/audit-log.txt" || return
    "$python" scripts/report_experience_trace.py "$dest/$1" > "$dest/$1/trace-log.txt"
}
failed=0
run_case p4 e3a4520f-ec82-4a92-9944-24ff8388fdda 3 || failed=1
run_case p6 e3a4520f-ec82-4a92-9944-24ff8388fdda 5 || failed=1
run_case c3 report-structure-20261202-dc0ad7b2 2 || failed=1
run_case c4 report-structure-20261202-dc0ad7b2 3 || failed=1
if c4=$("$python" -c 'import json,sys; r=json.load(open(sys.argv[1])); print(r["thread_id"] if r["after_status"]=="accepted" else "")' "$dest/c4/result.json") && [[ -n $c4 ]]; then
    run_case c4b "$c4" 4 || failed=1
else
    echo "C4b skipped: no accepted C4 version in this trial." >&2
fi
run_case c2 report-complex-20261202-3535f945 3 || failed=1
sha256sum -c "$dest/files.sha256" || failed=1
if [[ $(git diff --binary -- backend skills | sha256sum) != "$(cat "$dest/tracked-product-diff.sha256")" ]]; then
    echo "Tracked product diff changed during the trial." >&2
    failed=1
fi
exit "$failed"
