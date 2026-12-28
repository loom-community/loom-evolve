"""Deterministic validation for proposal edit declarations."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .genotype import PatchOp

COMPONENTS = {"prompt", "workflow", "harness"}
CONSTITUTIONAL = {"policy", "budget", "evaluator", "sealed", "journal", "promotion"}
OP_COMPONENTS = {
    "set_prompt": "prompt",
    "set_node_param": "workflow",
    "add_node": "workflow",
    "remove_node": "workflow",
    "add_edge": "workflow",
    "remove_edge": "workflow",
    "set_harness_param": "harness",
}


@dataclass(frozen=True)
class EditDeclaration:
    edit_id: str
    component: str
    hypothesis: str
    targets_mode: str
    predicted_affected: tuple[str, ...] = ()
    retroactive_check: str = ""
    regression_risk: str = ""
    files: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeclarationValidation:
    valid: bool
    errors: tuple[str, ...] = ()


def parse_edit_declarations(value: object) -> tuple[EditDeclaration, ...]:
    if value in (None, []):
        return ()
    if not isinstance(value, list):
        raise ValueError("edit_declarations must be a list")
    fields = {
        "edit_id", "component", "hypothesis", "targets_mode", "predicted_affected",
        "retroactive_check", "regression_risk", "files",
    }
    declarations = []
    for item in value:
        if not isinstance(item, dict) or set(item) - fields:
            raise ValueError("each edit declaration must be an object with known fields")
        declarations.append(EditDeclaration(
            edit_id=str(item.get("edit_id", "")),
            component=str(item.get("component", "")),
            hypothesis=str(item.get("hypothesis", "")),
            targets_mode=str(item.get("targets_mode", "")),
            predicted_affected=tuple(str(x) for x in item.get("predicted_affected", ())),
            retroactive_check=str(item.get("retroactive_check", "")),
            regression_risk=str(item.get("regression_risk", "")),
            files=tuple(str(x) for x in item.get("files", ())),
        ))
    return tuple(declarations)


def validate_edit_declarations(
    declarations: Iterable[EditDeclaration],
    patch: Iterable[PatchOp],
) -> DeclarationValidation:
    declarations = tuple(declarations)
    operations = tuple(patch)
    errors: list[str] = []
    ids = [item.edit_id for item in declarations]
    if len(ids) != len(set(ids)):
        errors.append("edit ids must be unique")
    if any(not item.edit_id.strip() for item in declarations):
        errors.append("edit id must not be empty")
    if any(item.component not in COMPONENTS for item in declarations):
        errors.append("edit component is not allowed")
    if any(item.component in CONSTITUTIONAL for item in declarations):
        errors.append("constitutional component cannot be declared")
    if any(not item.hypothesis.strip() for item in declarations):
        errors.append("hypothesis must not be empty")
    if any(not item.targets_mode.strip() for item in declarations):
        errors.append("targets_mode must not be empty")
    if any(len(item.files) != len(set(item.files)) for item in declarations):
        errors.append("declared files must be unique")
    declared = {item.component for item in declarations}
    actual = {OP_COMPONENTS.get(getattr(operation, "op", "")) for operation in operations}
    actual.discard(None)
    if declarations and not declared.intersection(actual):
        errors.append("declarations do not match patch operations")
    if len(declarations) > len(operations):
        errors.append("more declarations than patch operations")
    return DeclarationValidation(not errors, tuple(errors))
