import json
from pathlib import Path

import pytest

from tender_audit import run

EXAMPLE = Path(__file__).parents[1] / "examples/cases.json"


def test_one_or_many_cases(tmp_path):
    cases = run.load_cases(EXAMPLE)
    assert len(cases) == 2
    assert run.load_cases(EXAMPLE, 2) == [cases[1]]
    path = tmp_path / "input.json"
    path.write_text(json.dumps(cases[0].public_dict()))
    assert run.load_cases(path) == [cases[0]]
    with pytest.raises(ValueError):
        run.load_cases(path, 2)


@pytest.mark.parametrize(
    "invalid",
    [
        [],
        [{"case_id": 1}],
        {"dataset_id": " "},
        {"rule_names": "foo"},
        {"ground_truth": "private"},
        {"case_id": True},
    ],
)
def test_reject_invalid_input(tmp_path, invalid):
    path = tmp_path / "bad.json"
    row = json.loads(EXAMPLE.read_text())[0]
    value = invalid if isinstance(invalid, list) else {**row, **invalid}
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError):
        run.load_cases(path)
    path.write_text(json.dumps([row, row]))
    with pytest.raises(ValueError):
        run.load_cases(path)


def test_cli_offline_and_existing_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(run, "run_case", lambda *args: pytest.fail("unexpected worker"))
    args = ["--input", str(EXAMPLE), "--output", "test"]
    assert run.main(args) == 0
    assert not list(tmp_path.iterdir())
    (tmp_path / "test").mkdir()
    with pytest.raises(SystemExit):
        run.main([*args, "--enable-live-audit"])


def test_batch_keeps_failures_and_input_order(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "OUTPUT_ROOT", tmp_path)

    def fake(case, directory):
        return {
            "case_id": case.case_id,
            "status": "failed" if case.case_id == 1 else "completed",
        }

    monkeypatch.setattr(run, "run_case", fake)
    assert (
        run.main(
            [
                "--input",
                str(EXAMPLE),
                "--output",
                "batch",
                "--concurrency",
                "2",
                "--enable-live-audit",
            ]
        )
        == 1
    )
    rows = json.loads((tmp_path / "batch/summary.json").read_text())
    assert [r["status"] for r in rows] == ["failed", "completed"]


def test_delivery_checks_format_without_rewriting_or_scoring():
    from tender_audit.cases import validate_result

    case = run.load_cases(EXAMPLE)[0]
    report = {
        "case_id": case.case_id,
        "pass": False,
        "needs_review": False,
        "score": 0.8,
        "conclusion": "期限不同",
        "reference": "比较两处约定",
        "evidence": [{"chunk_id": "a", "quote": "概括", "position": ""}],
    }
    raw = json.dumps(report)
    validation = validate_result(raw, case)
    assert validation["valid"] and not validation["evidence_evaluated"]
    assert not validate_result(f"```json\n{raw}\n```", case)["valid"]
    assert not validate_result(raw, run.load_cases(EXAMPLE)[1])["valid"]


def test_sandbox_is_limited_to_case_files(tmp_path):
    from deerflow.sandbox.local.local_sandbox import PathMapping
    from tender_audit.sandbox import CaseSandbox

    work = tmp_path / "work"
    work.mkdir()
    sandbox = CaseSandbox(
        "test", path_mappings=[PathMapping("/mnt/user-data", str(work))]
    )
    sandbox.write_file("/mnt/user-data/result.txt", "example")
    assert (work / "result.txt").read_text() == "example"
    with pytest.raises(PermissionError):
        sandbox.read_file(str(EXAMPLE))
    with pytest.raises(PermissionError):
        sandbox.execute_command("pwd")
