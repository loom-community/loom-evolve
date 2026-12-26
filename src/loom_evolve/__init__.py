"""Governed scaffold evolution extension (disabled unless explicitly invoked)."""
from loom.extensions.registry import Extension, ExtensionRegistry, TrustLevel

from .archive import Archive
from .baselines import (
    ArmSummary,
    compare_arms,
    evaluate_arm,
    run_best_of_n,
    run_iid_random,
    run_majority_vote,
    run_placebo,
    run_single_step,
)
from .boundary import GovernedBoundary
from .config import ExperimentConfig, RunBudget
from .curation import CurationThresholds, classify_tasks, curate_tasks, curated_calibration
from .evaluator import CascadeEvaluator
from .experiment import EvolutionExperiment
from .genotype import Candidate
from .gepa_adapter import EvaluationBatch, LoomEvolveGEPAAdapter
from .proposer import (
    ProposalEngine,
    ScriptedModel,
    propose_crossover,
    propose_random,
    propose_reflective,
)
from .real_client import ModelReply, Sub2APIClient
from .report import ExperimentReport


def register(registry: ExtensionRegistry):
    """Entry-point hook. Catalog trust and human approval are non-negotiable."""
    extension = Extension(
        name="rsi", kind="experiment", value=EvolutionExperiment,
        description="Governed WorkflowSpec scaffold evolution experiment",
        trust=TrustLevel.CATALOG,
        scope=("workflow.evaluate", "archive.write"),
        permissions=("workflow.read", "archive.write"),
        requires_approval=True,
        source="loom_evolve",
    )
    return registry.register(extension)


__all__ = [
    "Archive", "ArmSummary", "Candidate", "CascadeEvaluator", "CurationThresholds", "EvaluationBatch",
    "EvolutionExperiment", "ExperimentConfig", "ExperimentReport", "GovernedBoundary",
    "LoomEvolveGEPAAdapter", "ModelReply", "ProposalEngine", "RunBudget", "ScriptedModel", "Sub2APIClient",
    "classify_tasks", "compare_arms", "curate_tasks", "curated_calibration", "evaluate_arm",
    "propose_crossover", "propose_random", "propose_reflective", "register",
    "run_best_of_n", "run_iid_random", "run_majority_vote", "run_placebo", "run_single_step",
]
