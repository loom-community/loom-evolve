"""Small governed evolution loop used by the v0.1 scaffold and CI example."""
from __future__ import annotations

from collections.abc import Awaitable, Callable

from .archive import Archive
from .config import ExperimentConfig
from .genotype import Candidate
from .governor import Governor
from .integrity import IntegritySession
from .report import ExperimentReport, build_report
from .selector import Fitness, next_generation, select_parents

Evaluator = Callable[[Candidate, int], Awaitable[Fitness]]
Mutator = Callable[[Candidate, int, int], Candidate]


class EvolutionExperiment:
    """Explicitly constructed experiment. Importing the extension starts nothing."""

    def __init__(self, config: ExperimentConfig, *, seeds: list[Candidate], evaluator: Evaluator,
                 mutator: Mutator, integrity: IntegritySession | None = None):
        if not seeds:
            raise ValueError("at least one seed is required")
        self.config = config
        self.seeds = seeds
        self.evaluator = evaluator
        self.mutator = mutator
        self.integrity = integrity

    async def run(self) -> ExperimentReport:
        archive = Archive(self.config.output_dir)
        archive.start_experiment(self.config)
        if self.integrity is not None:
            if self.integrity.archive is None:
                self.integrity.archive = archive
            self.integrity.verify_before_evaluation()
        governor = Governor(self.config)
        fitness: list[Fitness] = []
        for seed in self.seeds:
            archive.record_candidate(self.config.experiment_id, seed)
            value = await self.evaluator(seed, 0)
            fitness.append(value)
            archive.record_status(self.config.experiment_id, seed, "evaluated")
        seeds_fitness = list(fitness)
        completed = 0
        try:
            for generation in range(1, self.config.generations + 1):
                parents = select_parents(fitness, max(1, min(len(fitness), self.config.population_size)))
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
                fitness = next_generation(seeds_fitness, [*fitness, *children], self.config.population_size)
                completed = generation
                if governor.should_stop(generation):
                    break
        except KeyboardInterrupt:
            governor.interrupt()
        stop_reason = governor.stopped_reason or "generation_limit"
        finalists = [x.candidate.candidate_id for x in select_parents(fitness, min(3, len(fitness)))]
        for value in fitness:
            if value.candidate.candidate_id in finalists:
                archive.record_status(self.config.experiment_id, value.candidate, "finalist")
        archive.finish_experiment(self.config.experiment_id, "completed")
        if self.integrity is not None:
            self.integrity.finalize_journal()
        return build_report(
            archive, experiment_id=self.config.experiment_id,
            generations_completed=completed, stop_reason=stop_reason, finalists=finalists,
            budget={"cost_cap": self.config.budget_cost_cap, "task_run_cap": self.config.task_run_cap},
            integrity=self.integrity,
        )
