"""Unit tests for HarnessSFT Multi-LoRA role routing and CLI integration."""

from __future__ import annotations

from pathlib import Path

from dcc_harness.evaluation.benchmark_runner import Settings, effective_app
from scripts.infer_sp_benchmarks import parser as build_infer_parser

ROOT = Path(__file__).resolve().parents[1]


def test_multilora_role_model_routing_and_aux_role_binding():
    settings = Settings(
        config=str(ROOT / "configs/stackplanner_benchmarks.yaml"),
        base_url="http://127.0.0.1:8015/v1",
        model="bb-central-lora",
        researcher_model="bb-researcher-lora",
        coder_model="bb-coder-lora",
        coder_base_url="http://127.0.0.1:8016/v1",
        thinking="disabled",
    )
    app = effective_app(settings, "clause")
    model_map = {m.name: (m.model, m.model_dump().get("base_url")) for m in app.models}
    assert model_map["benchmark-model"] == ("bb-central-lora", "http://127.0.0.1:8015/v1")
    assert model_map["researcher-benchmark-model"] == ("bb-researcher-lora", "http://127.0.0.1:8015/v1")
    assert model_map["coder-benchmark-model"] == ("bb-coder-lora", "http://127.0.0.1:8016/v1")

    assert app.subagents.agents["sp-researcher"].model == "researcher-benchmark-model"
    assert app.subagents.agents["sp-coder"].model == "coder-benchmark-model"
    assert app.subagents.agents["sp-perception"].model == "researcher-benchmark-model"
    assert app.subagents.agents["sp-outline"].model == "researcher-benchmark-model"
    assert app.subagents.agents["sp-reporter"].model == "researcher-benchmark-model"
    # Per-role single-turn limits from YAML remain preserved alongside model overrides
    assert app.subagents.get_max_tokens_per_step_for("sp-researcher") == 4096
    assert app.subagents.get_max_tokens_per_step_for("sp-reporter") == 8192


def test_infer_cli_parses_multilora_role_flags():
    cli = build_infer_parser()
    args = cli.parse_args(
        [
            "--config",
            str(ROOT / "configs/stackplanner_benchmarks.yaml"),
            "--benchmark",
            "clause",
            "--researcher-model",
            "bb-researcher-lora",
            "--coder-model",
            "bb-coder-lora",
            "--reporter-model",
            "bb-reporter-lora",
        ]
    )
    assert args.researcher_model == "bb-researcher-lora"
    assert args.coder_model == "bb-coder-lora"
    assert args.reporter_model == "bb-reporter-lora"
