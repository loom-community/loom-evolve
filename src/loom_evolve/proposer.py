"""Governed v0.3 patch proposers: reflective, random, and crossover."""
from __future__ import annotations

import inspect
import json
import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from .archive import Archive
from .edit_declaration import EditDeclaration, parse_edit_declarations, validate_edit_declarations
from .evaluator import build_proposer_context
from .genotype import Candidate, PatchOp, SetPrompt, apply_patch, parse_patch, static_validate
from .governor import Governor


class ModelClient(Protocol):
    def propose(self, context: dict[str, Any]) -> Any: ...


@dataclass(frozen=True)
class Proposal:
    candidate: Candidate | None
    parent_ids: tuple[str, ...]
    operations: tuple[PatchOp, ...]
    proposer: str
    rationale: str
    edit_declarations: tuple[EditDeclaration, ...] = ()
    rejected: tuple[str, ...] = ()
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    tokens: int = 0
    cost: float = 0.0
    edit_declaration_payload: object = ()


@dataclass
class ProposalStats:
    proposed: int = 0
    valid: int = 0
    rejected: int = 0
    reasons: Counter[str] = field(default_factory=Counter)

    def reject(self, reason: str) -> None:
        self.rejected += 1
        self.reasons[reason] += 1


class ScriptedModel:
    """Deterministic injected patch client; it never accesses sealed data or keys."""

    def __init__(self, responses: Sequence[dict[str, Any] | list[dict[str, Any]]], *,
                 tokens_per_call: int = 0, cost_per_call: float = 0.0):
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.tokens_per_call = tokens_per_call
        self.cost_per_call = cost_per_call

    def propose(self, context: dict[str, Any]) -> Any:
        self.calls.append(context)
        response = self.responses.pop(0) if self.responses else {"operations": [], "rationale": "no-op"}
        if self.tokens_per_call or self.cost_per_call:
            return response, self.tokens_per_call, self.cost_per_call
        return response


def _reason(error: Exception) -> str:
    text = str(error).lower()
    if "constitutional" in text or "sealed" in text or "evaluation" in text or "bypass" in text:
        return "constitutional"
    if "at most 3" in text:
        return "structure_limit"
    if "duplicate" in text:
        return "duplicate"
    if "not allowed" in text or "unknown" in text or "invalid" in text:
        return "static_validation"
    return "static_validation"


def _model_response(model: Any, context: dict[str, Any]) -> tuple[Any, int, float]:
    response = model.propose(context) if hasattr(model, "propose") else model(context)
    if inspect.isawaitable(response):
        raise TypeError("async proposal clients must be adapted by the host")
    tokens = cost = 0
    if isinstance(response, tuple) and len(response) == 3:
        response, tokens, cost = response
    return response, int(tokens), float(cost)


def _operations(
    response: Any,
) -> tuple[list[dict[str, Any]], str, tuple[EditDeclaration, ...], object, tuple[str, ...]]:
    if isinstance(response, str):
        response = json.loads(response)
    if isinstance(response, list):
        return response, "scripted patch", (), [], ()
    if not isinstance(response, dict):
        raise ValueError("proposal must be an object or operation list")
    payload = response.get("edit_declarations", [])
    try:
        declarations = parse_edit_declarations(payload)
    except ValueError as error:
        declarations = ()
        declaration_errors = (f"malformed edit declaration: {error}",)
    else:
        declaration_errors = ()
    return (
        list(response.get("operations", response.get("patch", []))),
        str(response.get("rationale", "")),
        declarations,
        payload,
        declaration_errors,
    )


def propose_reflective(parent: Candidate, failures: Sequence[dict[str, Any]], *, model: Any,
                       generation: int = 0, proposer_name: str = "scripted-model") -> Proposal:
    context = build_proposer_context(candidate=parent, failures=failures)
    response, tokens, cost = _model_response(model, context)
    raw, rationale, declarations, payload, declaration_errors = _operations(response)
    return _apply_operations(
        parent,
        raw,
        rationale=rationale,
        proposer=proposer_name,
        generation=generation,
        tokens=tokens,
        cost=cost,
        edit_declarations=declarations,
        edit_declaration_payload=payload,
        initial_rejected=declaration_errors,
    )


def propose_random(parent: Candidate, *, seed: int, generation: int = 0) -> Proposal:
    rng = random.Random(seed)
    node = next((n for n in parent.spec.nodes if n.type in {"llm", "agent"}), parent.spec.nodes[0])
    operation = SetPrompt(node_id=node.id, text=f"deterministic variant {rng.randrange(1_000_000)}")
    return _apply_operations(parent, [operation.model_dump(mode="json")], rationale="seeded random mutation",
                             proposer=f"random:{seed}", generation=generation)


def propose_crossover(left: Candidate, right: Candidate, *, seed: int, generation: int = 0,
                      model: Any | None = None, failures: Sequence[dict[str, Any]] = ()) -> Proposal:
    rng = random.Random(seed)
    left_nodes = {node.id: node for node in left.spec.nodes}
    right_prompts = [node for node in right.spec.nodes if node.type in {"llm", "agent"}]
    operations: list[dict[str, Any]] = []
    if right_prompts:
        node = rng.choice(right_prompts)
        config = node.config if isinstance(node.config, dict) else {}
        prompt = config.get("prompt", {})
        text = prompt.get("user", "") if isinstance(prompt, dict) else str(prompt)
        target = node.id if node.id in left_nodes else next(iter(left_nodes))
        operations.append(SetPrompt(node_id=target, text=text).model_dump(mode="json"))
    tokens = 0
    cost = 0.0
    if model is not None and len(operations) < 3:
        reflective = propose_reflective(left, failures, model=model, generation=generation,
                                         proposer_name="crossover-reflective")
        operations.extend(op.model_dump(mode="json") for op in reflective.operations[:1])
        tokens, cost = reflective.tokens, reflective.cost
    return _apply_operations(left, operations[:3], rationale="crossover of two Pareto parents",
                             proposer=f"crossover:{seed}", generation=generation,
                             parent_ids=(left.candidate_id, right.candidate_id), tokens=tokens, cost=cost)


def _apply_operations(parent: Candidate, raw: list[dict[str, Any]], *, rationale: str,
                      proposer: str, generation: int, parent_ids: tuple[str, ...] = (),
                      tokens: int = 0, cost: float = 0.0,
                      edit_declarations: tuple[EditDeclaration, ...] = (),
                      edit_declaration_payload: object = (),
                      initial_rejected: tuple[str, ...] = ()) -> Proposal:
    parent_ids = parent_ids or (parent.candidate_id,)
    rejected: list[str] = list(initial_rejected)
    accepted: list[PatchOp] = []
    current_spec, current_harness = parent.spec, dict(parent.harness)
    if len(raw) > 3:
        rejected.append("structure_limit")
        raw = raw[:3]
    for item in raw:
        try:
            op = parse_patch([item])[0]
            current_spec, current_harness = apply_patch(current_spec, current_harness, [op])
            accepted.append(op)
        except Exception as exc:
            rejected.append(_reason(exc))
    candidate = None
    if accepted:
        candidate = Candidate(current_spec, current_harness, parent_ids=parent_ids, patch=tuple(accepted),
                             rationale=rationale, proposer=proposer, generation=generation,
                             edit_declarations=edit_declarations)
    return Proposal(
        candidate=candidate,
        parent_ids=parent_ids,
        operations=tuple(accepted),
        proposer=proposer,
        rationale=rationale,
        edit_declarations=edit_declarations,
        edit_declaration_payload=edit_declaration_payload,
        rejected=tuple(rejected),
        tokens=tokens,
        cost=cost,
    )


class ProposalEngine:
    """Validate, account, and archive proposals before evaluation."""

    def __init__(self, *, archive: Archive, governor: Governor, allowed_node_types: set[str],
                 allowed_tools: set[str], sealed_markers: set[str]):
        self.archive = archive
        self.governor = governor
        self.allowed_node_types = allowed_node_types
        self.allowed_tools = allowed_tools
        self.sealed_markers = sealed_markers

    def run(self, mode: str, create: Any, *, projected_tokens: int = 0,
            projected_cost: float = 0.0) -> Candidate | None:
        # The budget check is deliberately before create(), preventing an off-ledger call.
        self.governor.reserve_proposal(projected_tokens=projected_tokens, projected_cost=projected_cost)
        proposal: Proposal = create()
        self.governor.record_proposal_cost(tokens=proposal.tokens, cost=proposal.cost)
        reasons = list(proposal.rejected)
        candidate = proposal.candidate
        if candidate is not None:
            reasons.extend(validate_edit_declarations(
                proposal.edit_declarations, proposal.operations
            ).errors)
            validation = static_validate(
                candidate.spec, candidate.harness, allowed_node_types=self.allowed_node_types,
                allowed_tools=self.allowed_tools, sealed_markers=self.sealed_markers,
                known_candidate_ids=self.archive.candidate_ids(),
            )
            reasons.extend(validation.errors)
            if validation.constitutional_violations:
                self.governor.record_constitutional_violations(validation.constitutional_violations)
        if candidate is None and not reasons:
            reasons.append("static_validation")
        status = "valid" if candidate is not None and not reasons else "rejected"
        reason = _classify_reasons(reasons) if reasons else None
        self.archive.record_proposal(
            self.governor.config.experiment_id, mode=mode, parent_ids=proposal.parent_ids,
            patch=[op.model_dump(mode="json") for op in proposal.operations], proposer=proposal.proposer,
            rationale=proposal.rationale, created_at=proposal.created_at, status=status,
            rejection_reason=reason, tokens=proposal.tokens, cost=proposal.cost,
            edit_declarations=proposal.edit_declaration_payload,
        )
        if candidate is not None:
            self.archive.record_candidate(
                self.governor.config.experiment_id, candidate,
                status="proposed" if status == "valid" else "rejected_static",
                proposal_mode=mode, rejection_reason=reason,
                proposal_tokens=proposal.tokens, proposal_cost=proposal.cost,
            )
        if status == "rejected":
            return None
        return candidate


def _classify_reasons(reasons: Sequence[str]) -> str:
    text = " ".join(reasons).lower()
    if "constitutional" in text or "sealed" in text or "forbidden_instruction" in text:
        return "constitutional"
    if "limit:" in text or "structure_limit" in text:
        return "structure_limit"
    if "duplicate" in text:
        return "duplicate"
    if "tool:not_allowed" in text or "node_type:" in text:
        return "unauthorized"
    return "static_validation"
