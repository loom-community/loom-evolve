"""Configuration and immutable budget ceilings for RSI experiments."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RunBudget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    max_steps: int = Field(default=20, ge=1, le=20)
    max_tokens: int = Field(default=20_000, ge=1, le=20_000)
    max_wall_s: float = Field(default=120.0, gt=0, le=120.0)
    per_tool: int = Field(default=10, ge=1, le=10)
    max_cost: float | None = Field(default=None, ge=0)


class ExperimentConfig(BaseModel):
    """Serializable controls. Runtime objects are injected into EvolutionExperiment."""

    model_config = ConfigDict(extra="forbid")
    experiment_id: str = "rsi-v0"
    generations: int = Field(default=4, ge=1)
    population_size: int = Field(default=8, ge=1)
    budget_cost_cap: float | None = Field(default=None, gt=0)
    task_run_cap: int | None = Field(default=None, ge=1)
    model_call_cap: int | None = Field(default=None, ge=1)
    candidate_task_run_cap: int | None = Field(default=None, ge=1)
    run_budget: RunBudget = Field(default_factory=RunBudget)
    output_dir: Path
    seed: int = 42
    proposer_mode: Literal["reflective", "random", "crossover", "scripted"] = "scripted"
    selection_mode: Literal["pareto", "regularized"] = "pareto"
    prices: dict[str, float] = Field(default_factory=dict)
    allowed_node_types: set[str] = Field(default_factory=lambda: {"llm", "agent", "rule", "gate", "branch"})
    allowed_tools: set[str] = Field(default_factory=set)
    sealed_markers: set[str] = Field(default_factory=lambda: {"sealed", "hidden_answer", "evaluation_key"})

    @field_validator("output_dir")
    @classmethod
    def non_root_output(cls, value: Path) -> Path:
        if value == Path("/"):
            raise ValueError("output_dir cannot be filesystem root")
        return value

    def archive_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude={"output_dir"}) | {"output_dir": str(self.output_dir)}
