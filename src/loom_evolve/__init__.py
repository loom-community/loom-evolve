"""Governed scaffold evolution extension (disabled unless explicitly invoked)."""
from loom.extensions.registry import Extension, ExtensionRegistry, TrustLevel

from .archive import Archive
from .boundary import GovernedBoundary
from .config import ExperimentConfig, RunBudget
from .evaluator import CascadeEvaluator
from .experiment import EvolutionExperiment
from .genotype import Candidate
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
    "Archive", "Candidate", "CascadeEvaluator", "EvolutionExperiment", "ExperimentConfig", "ExperimentReport",
    "GovernedBoundary", "ModelReply", "ProposalEngine", "RunBudget", "ScriptedModel", "Sub2APIClient",
    "propose_crossover", "propose_random", "propose_reflective", "register",
]
