"""Small governed evolution loop used by the v0.1 scaffold and CI example."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from .archive import Archive
from .config import ExperimentConfig
from .genotype import Candidate
from .governor import Governor
from .integrity import IntegritySession
from .regularized_selector import RegularizedSelector
from .report import ExperimentReport, build_report
from .selector import Fitness, next_generation, select_parents

Evaluator = Callable[[Candidate, int], Awaitable[Fitness]]
Mutator = Callable[[Candidate, int, int], Candidate]


class EvolutionExperiment:
    """Explicitly constructed experiment. Importing the extension starts nothing."""

    def __init__(self, config: ExperimentConfig, *, seeds: list[Candidate], evaluator: Evaluator,
                 mutator: Mutator, integrity: IntegritySession | None = None,
                 governor: Governor | None = None):
        if not seeds:
            raise ValueError("at least one seed is required")
        self.config = config
        self.seeds = seeds
        self.evaluator = evaluator
        self.mutator = mutator
        self.integrity = integrity
        self.governor = governor

    def _shared_governor(self) -> Governor:
        evaluator_governor = getattr(self.evaluator, "governor", None)
        if self.governor is not None and evaluator_governor is not None:
            if self.governor is not evaluator_governor:
                raise ValueError("experiment and evaluator must share one Governor")
        governor = self.governor or evaluator_governor or Governor(self.config)
        if governor.config != self.config:
            raise ValueError("experiment and governor configs must match")
        self.governor = governor
        return governor

    @staticmethod
    def _components(values: list[Fitness]) -> set[str]:
        return {
            operation.op
            for value in values
            for operation in value.candidate.patch
        }

    @staticmethod
    def _incumbent(values: list[Fitness]) -> Fitness:
        return max(
            values,
            key=lambda item: (
                item.mean_score,
                item.success_rate,
                -item.average_cost,
                -item.average_steps,
                item.candidate.candidate_id,
            ),
        )

    def _select_regularized(
        self,
        incumbent: Fitness,
        candidates: list[Fitness],
        historical_best: float,
        tried_components: set[str],
    ) -> Fitness | None:
        selector = RegularizedSelector()
        components = {
            value.candidate.candidate_id: tuple(
                operation.op for operation in value.candidate.patch
            )
            for value in candidates
        }
        winner, _ = selector.select(
            incumbent,
            candidates,
            historical_best,
            components=components,
            tried_components=tried_components,
        )
        return winner

    async def run(self) -> ExperimentReport:
        archive = Archive(self.config.output_dir)
        archive.start_experiment(self.config)
        if self.integrity is not None:
            if self.integrity.archive is None:
                self.integrity.archive = archive
            self.integrity.verify_before_evaluation()
        governor = self._shared_governor()
        fitness: list[Fitness] = []
        completed = 0
        experiment_status = "completed"
        try:
            for seed in self.seeds:
                archive.record_candidate(self.config.experiment_id, seed)
                value = await self.evaluator(seed, 0)
                fitness.append(value)
                archive.record_status(self.config.experiment_id, seed, "evaluated")
            seeds_fitness = list(fitness)
            historical_best = max(value.mean_score for value in fitness)
            tried_components = self._components(fitness)
            for generation in range(1, self.config.generations + 1):
                if self.config.selection_mode == "regularized":
                    parents = [self._incumbent(fitness)]
                else:
                    parents = select_parents(
                        fitness, max(1, min(len(fitness), self.config.population_size))
                    )
                children: list[Fitness] = []
                for index in range(self.config.population_size):
                    parent = parents[index % len(parents)].candidate
                    candidate = self.mutator(parent, generation, index)
                    if archive.exists(candidate.candidate_id):
                        continue
                    archive.record_candidate(self.config.experiment_id, candidate)
                    value = await self.evaluator(candidate, generation)
                    children.append(value)
                    archive.record_status(self.config.experiment_id, candidate, "evaluated")
                if self.config.selection_mode == "regularized":
                    incumbent = self._incumbent(fitness)
                    winner = self._select_regularized(
                        incumbent, children, historical_best, tried_components
                    )
                    historical_best = max(
                        historical_best,
                        *(value.mean_score for value in children),
                    )
                    tried_components.update(self._components(children))
                    fitness = [winner or incumbent]
                else:
                    fitness = next_generation(
                        seeds_fitness, [*fitness, *children], self.config.population_size
                    )
                completed = generation
                if governor.should_stop(generation):
                    break
        except (KeyboardInterrupt, asyncio.CancelledError):
            governor.interrupt()
            experiment_status = "interrupted"
        except Exception:
            experiment_status = "failed"
            if not governor.stopped_reason:
                governor.stopped_reason = "evaluation_error"
            raise
        finally:
            stop_reason = governor.stopped_reason or "generation_limit"
            finalists = [
                value.candidate.candidate_id
                for value in select_parents(fitness, min(3, len(fitness)))
            ] if fitness else []
            for value in fitness:
                if value.candidate.candidate_id in finalists:
                    archive.record_status(self.config.experiment_id, value.candidate, "finalist")
            archive.finish_experiment(self.config.experiment_id, experiment_status)
        if self.integrity is not None:
            self.integrity.finalize_journal()
        return build_report(
            archive, experiment_id=self.config.experiment_id,
            generations_completed=completed, stop_reason=stop_reason, finalists=finalists,
            budget={"cost_cap": self.config.budget_cost_cap, "task_run_cap": self.config.task_run_cap},
            integrity=self.integrity,
        )
