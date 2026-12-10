"""Explicit, graph-local application hooks; never loaded from client metadata."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from deerflow.sp.subagents.adapter import SPSubagentResult, SPSubagentTask
from deerflow.subagents.config import SubagentConfig


@dataclass(frozen=True, slots=True)
class SPExecutionExtensions:
    central_prompt: str | None = None
    central_runtime_prompt: str | None = None
    central_middlewares: tuple[Any, ...] = ()
    prepare_task: Callable[[SPSubagentTask], None] | None = None
    prepare_result: Callable[[SPSubagentTask, SPSubagentResult], None] | None = None
    configure_subagent: Callable[[SPSubagentTask, SubagentConfig], SubagentConfig] | None = None
    subagent_middlewares: Callable[[SPSubagentTask], tuple[Any, ...]] | None = None
