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
from .edit_declaration import (
    DeclarationValidation,
    EditDeclaration,
    parse_edit_declarations,
    validate_edit_declarations,
)
from .evaluator import CascadeEvaluator
from .experiment import EvolutionExperiment
from .genotype import Candidate
from .gepa_adapter import EvaluationBatch, LoomEvolveGEPAAdapter
from .integrity import (
    IntegrityError,
    IntegritySession,
    build_manifest,
    contamination_categories,
    manifest_commitment,
    probe_candidate_context,
    record_journal_digest,
    runtime_integrity_check,
    verify_journal_digest,
    verify_manifest,
)
from .proposer import (
    ProposalEngine,
    ScriptedModel,
    propose_crossover,
    propose_random,
    propose_reflective,
)
from .real_client import ModelReply, Sub2APIClient
from .regularized_selector import RegularizedSelector, SelectionDecision, SelectionPolicy
from .report import ExperimentReport
from .retention import RetentionEntry, RetentionPolicy, RetentionResult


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
    "Archive",
    "ArmSummary",
    "Candidate",
    "CascadeEvaluator",
    "CurationThresholds",
    "DeclarationValidation",
    "EditDeclaration",
    "EvaluationBatch",
    "EvolutionExperiment",
    "ExperimentConfig",
    "ExperimentReport",
    "GovernedBoundary",
    "IntegrityError",
    "IntegritySession",
    "LoomEvolveGEPAAdapter",
    "ModelReply",
    "ProposalEngine",
    "RegularizedSelector",
    "RetentionEntry",
    "RetentionPolicy",
    "RetentionResult",
    "RunBudget",
    "ScriptedModel",
    "SelectionDecision",
    "SelectionPolicy",
    "Sub2APIClient",
    "build_manifest",
    "classify_tasks",
    "compare_arms",
    "contamination_categories",
    "curate_tasks",
    "curated_calibration",
    "evaluate_arm",
    "manifest_commitment",
    "parse_edit_declarations",
    "probe_candidate_context",
    "propose_crossover",
    "propose_random",
    "propose_reflective",
    "record_journal_digest",
    "register",
    "run_best_of_n",
    "run_iid_random",
    "run_majority_vote",
    "run_placebo",
    "run_single_step",
    "runtime_integrity_check",
    "validate_edit_declarations",
    "verify_journal_digest",
    "verify_manifest",
]
