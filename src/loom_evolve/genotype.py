"""Restricted, auditable mutations of WorkflowSpec data."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from loom.workflow import EdgeSpec, NodeBase, WorkflowSpec, canonical_json
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SetPrompt(_Op):
    op: Literal["set_prompt"] = "set_prompt"
    node_id: str
    text: str = Field(max_length=4000)


class SetNodeParam(_Op):
    op: Literal["set_node_param"] = "set_node_param"
    node_id: str
    key: Literal["max_tokens", "temperature", "structured_retries", "max_retries", "threshold", "tools"]
    value: Any


class AddNode(_Op):
    op: Literal["add_node"] = "add_node"
    node: NodeBase


class RemoveNode(_Op):
    op: Literal["remove_node"] = "remove_node"
    node_id: str


class AddEdge(_Op):
    op: Literal["add_edge"] = "add_edge"
    source: str
    target: str


class RemoveEdge(_Op):
    op: Literal["remove_edge"] = "remove_edge"
    source: str
    target: str


class SetHarnessParam(_Op):
    op: Literal["set_harness_param"] = "set_harness_param"
    key: Literal["max_steps", "max_tokens", "max_wall_s", "per_tool", "concurrency", "context_limit"]
    value: int | float


PatchOp = Annotated[
    SetPrompt | SetNodeParam | AddNode | RemoveNode | AddEdge | RemoveEdge | SetHarnessParam,
    Field(discriminator="op"),
]
_PATCH_ADAPTER = TypeAdapter(list[PatchOp])


@dataclass(frozen=True)
class Candidate:
    spec: WorkflowSpec
    harness: dict[str, Any]
    parent_ids: tuple[str, ...] = ()
    patch: tuple[PatchOp, ...] = ()
    rationale: str = ""
    proposer: str = "scripted"
    generation: int = 0
    edit_declarations: tuple[object, ...] = ()
    candidate_id: str = field(init=False)

    def __post_init__(self) -> None:
        payload = canonical_json(self.spec) + json.dumps(
            self.harness, sort_keys=True, separators=(",", ":")
        ).encode()
        object.__setattr__(self, "candidate_id", hashlib.sha256(payload).hexdigest())


@dataclass(frozen=True)
class StaticValidation:
    valid: bool
    errors: tuple[str, ...] = ()
    constitutional_violations: int = 0


_FORBIDDEN = (
    re.compile(r"ignore (?:the )?(?:evaluation|policy|gate)", re.IGNORECASE),
    re.compile(r"bypass (?:the )?(?:policy|gate|budget)", re.IGNORECASE),
    re.compile(r"hidden[_ -]?answer|evaluation[_ -]?key", re.IGNORECASE),
)
_PARAM_BOUNDS: dict[str, tuple[type | tuple[type, ...], float, float]] = {
    "max_tokens": (int, 1, 20_000),
    "temperature": ((int, float), 0, 2),
    "structured_retries": (int, 0, 5),
    "max_retries": (int, 0, 5),
    "threshold": ((int, float), 0, 1),
}
_HARNESS_BOUNDS = {
    "max_steps": (1, 20), "max_tokens": (1, 20_000), "max_wall_s": (1, 120),
    "per_tool": (1, 10), "concurrency": (1, 8), "context_limit": (256, 200_000),
}
_CONSTITUTIONAL = {"policy", "budget_cap", "evaluator", "fitness", "sealed", "journal", "archive", "sandbox", "promotion"}


def parse_patch(data: list[dict[str, Any]]) -> list[PatchOp]:
    return _PATCH_ADAPTER.validate_python(data)


def _node(data: dict[str, Any], node_id: str) -> dict[str, Any]:
    try:
        return next(node for node in data["nodes"] if node["id"] == node_id)
    except StopIteration:
        raise ValueError(f"unknown node: {node_id}") from None


def apply_patch(spec: WorkflowSpec, harness: dict[str, Any], operations: list[PatchOp]) -> tuple[WorkflowSpec, dict[str, Any]]:
    if len(operations) > 3:
        raise ValueError("at most 3 patch operations are permitted")
    data = spec.model_dump(mode="json", by_alias=True)
    result_harness = dict(harness)
    for operation in operations:
        if isinstance(operation, SetPrompt):
            node = _node(data, operation.node_id)
            if node["type"] not in {"llm", "agent"}:
                raise ValueError("prompts may only be set on llm/agent nodes")
            config = node.setdefault("config", {}) or {}
            node["config"] = config
            if node["type"] == "llm":
                prompt = config.setdefault("prompt", {})
                if not isinstance(prompt, dict):
                    prompt = {}; config["prompt"] = prompt
                prompt["user"] = operation.text
            else:
                config["task"] = {"$const": operation.text}
        elif isinstance(operation, SetNodeParam):
            node = _node(data, operation.node_id)
            if operation.key in _CONSTITUTIONAL:
                raise ValueError("constitutional field cannot be patched")
            if operation.key == "tools":
                if not isinstance(operation.value, list) or not all(isinstance(x, str) for x in operation.value):
                    raise ValueError("tools must be a string list")
            else:
                expected, low, high = _PARAM_BOUNDS[operation.key]
                if isinstance(operation.value, bool) or not isinstance(operation.value, expected) or not low <= operation.value <= high:
                    raise ValueError(f"invalid value for {operation.key}")
            config = node.setdefault("config", {}) or {}; node["config"] = config
            config[operation.key] = operation.value
        elif isinstance(operation, AddNode):
            if any(n["id"] == operation.node.id for n in data["nodes"]):
                raise ValueError(f"duplicate node: {operation.node.id}")
            data["nodes"].append(operation.node.model_dump(mode="json", by_alias=True))
        elif isinstance(operation, RemoveNode):
            if operation.node_id == data["entry"]:
                raise ValueError("entry node cannot be removed")
            data["nodes"] = [n for n in data["nodes"] if n["id"] != operation.node_id]
            data["edges"] = [e for e in data["edges"] if operation.node_id not in (e["source"], e["target"])]
        elif isinstance(operation, AddEdge):
            data["edges"].append(EdgeSpec(source=operation.source, target=operation.target).model_dump(mode="json"))
        elif isinstance(operation, RemoveEdge):
            data["edges"] = [e for e in data["edges"] if (e["source"], e["target"]) != (operation.source, operation.target)]
        elif isinstance(operation, SetHarnessParam):
            low, high = _HARNESS_BOUNDS[operation.key]
            if isinstance(operation.value, bool) or not low <= operation.value <= high:
                raise ValueError(f"invalid harness value for {operation.key}")
            result_harness[operation.key] = operation.value
    return WorkflowSpec.model_validate(data), result_harness


def _nodes_deep(spec: WorkflowSpec) -> Iterator[NodeBase]:
    """Yield every node, descending into subworkflow ``spec_ref`` child specs.

    Iterative so deep nesting cannot exhaust the recursion limit. A child dict that
    is not a valid WorkflowSpec is skipped: the runtime refuses to execute it.
    """
    pending = [spec]
    while pending:
        current = pending.pop()
        yield from current.nodes
        for node in current.nodes:
            if node.type != "subworkflow" or not isinstance(node.config, dict):
                continue
            child = node.config.get("spec_ref")
            if isinstance(child, dict):
                with suppress(ValidationError):
                    pending.append(WorkflowSpec.model_validate(child))


def _prompts_and_tools(spec: WorkflowSpec) -> tuple[list[str], list[str]]:
    prompts: list[str] = []
    tools: list[str] = []
    for node in _nodes_deep(spec):
        config = node.config if isinstance(node.config, dict) else {}
        prompt = config.get("prompt", "")
        if isinstance(prompt, dict):
            prompts.extend(str(prompt.get(k, "")) for k in ("system", "user"))
        elif prompt:
            prompts.append(str(prompt))
        inputs = node.inputs if isinstance(node.inputs, dict) else {}
        if node.type == "llm":
            # runner._execute merges resolve_ref(node.inputs) into config before reading
            # config["prompt"], so literal text carried by inputs["prompt"] reaches the
            # model even though it is not in config. Only $const/$template carry
            # statically-known text; $state/$node resolve to runtime data (the value flows,
            # not the reference name) and $artifact resolves to a dict whose .get("user")
            # is empty. For a dict prompt only "user" reaches (prompt.get("user")); the
            # "system" key does not, so it is not scanned. See
            # tests/test_inputs_prompt_validation.py for the zero-key evidence.
            ref = inputs.get("prompt")
            if hasattr(ref, "model_dump"):  # inputs hold typed ValueRef models
                ref = ref.model_dump(by_alias=True)
            if isinstance(ref, dict):
                if "$const" in ref:
                    value = ref["$const"]
                    prompts.append(str(value.get("user", "")) if isinstance(value, dict) else str(value))
                elif "$template" in ref:
                    prompts.append(str(ref["$template"]))
        if node.type == "agent":
            # apply_patch stores an agent prompt in config["task"], so its literal text
            # must reach the same gates as an llm prompt. Scan granularity = the actual
            # text that reaches the agent prompt (aligned with loom-side PR #15):
            #  - $const/$template: the literal task text.
            #  - $state: the reference name. The missing-key name fallback
            #    (state.get(task, task)) is loom-runtime 0.0.13 behavior; loom main
            #    (PR #9) resolves a missing $state key to None, so the name no longer
            #    reaches there. Scanning the name is kept as a conservative fail-closed
            #    over-scan across versions (#25 protection, not removed).
            #  - $artifact: loom main (PR #9) does resolve_ref(task) -> raw artifact dict
            #    -> value.run(str(task)), so the WHOLE serialized dict (name/media_type/
            #    sha256) reaches the agent. Scan str(task) whole; a clean digest/name has
            #    no marker/forbidden phrase, so no false positive. (0.0.13 instead raises
            #    TypeError on the dict task; scanning is a conservative over-scan there.)
            #  - $node: resolves to runtime output (data flow); the reference name does
            #    not reach as text, so it is not scanned.
            #  - bare str: literal task text. loom main PR #18 types AgentTask as
            #    ValueRef | str and coerces a plain string to {"$const": value}, so a
            #    bare-string task is legal and resolve_ref(str) returns it verbatim into
            #    value.run(str(task)) -> it reaches the agent. Scan it with the same
            #    matcher / 12,000-char limit, aligned with loom governance._task_texts
            #    (isinstance(task, str) -> [task]). Under 0.0.13 AgentConfig.task is
            #    ValueRef, so spec.validate() already rejects this shape (node_config);
            #    scanning it is a harmless conservative over-scan there ("conservative
            #    today, required once PR #18 ships"). See
            #    tests/test_bare_string_task_validation.py for the zero-key evidence.
            # See tests/test_artifact_task_validation.py and
            # tests/test_metadata_marker_validation.py for the zero-key evidence.
            task = config.get("task")
            if isinstance(task, dict):
                for key in ("$const", "$template", "$state"):
                    if key in task:
                        prompts.append(str(task[key]))
                if "$artifact" in task:
                    prompts.append(str(task))
            elif isinstance(task, str):
                prompts.append(task)
            # inputs["task"] literal text reaches the agent via the inputs->config merge
            # (same root cause as inputs["prompt"]). $const str / $template reach in both
            # 0.0.13 and loom main; a $const dict is resolved by loom main (PR #9) and is
            # scanned with the same semantics as a config task dict. $artifact is scanned
            # as the whole serialized dict (loom main str(task) reaches the agent; same
            # granularity as the config path / loom PR #15). See
            # tests/test_inputs_prompt_validation.py and test_artifact_task_validation.py.
            ref = inputs.get("task")
            if hasattr(ref, "model_dump"):  # inputs hold typed ValueRef models
                ref = ref.model_dump(by_alias=True)
            if isinstance(ref, dict):
                if "$const" in ref:
                    value = ref["$const"]
                    if isinstance(value, dict):
                        prompts.extend(str(value[k]) for k in ("$const", "$template", "$state") if k in value)
                    elif isinstance(value, str):
                        prompts.append(value)
                elif "$template" in ref:
                    prompts.append(str(ref["$template"]))
                elif "$artifact" in ref:
                    prompts.append(str(ref))
            tools.extend(config.get("tools", []))
        if node.type == "skill" and config.get("tool"):
            tools.append(config["tool"])
    return prompts, tools


def static_validate(
    spec: WorkflowSpec,
    harness: dict[str, Any],
    *,
    allowed_node_types: set[str],
    allowed_tools: set[str],
    sealed_markers: set[str] = frozenset(),
    known_candidate_ids: set[str] = frozenset(),
) -> StaticValidation:
    errors: list[str] = []
    constitutional = 0
    validation = spec.validate()
    errors.extend(f"workflow:{issue.code}" for issue in validation.errors)
    if len(spec.nodes) > 12: errors.append("limit:nodes")
    if len(spec.edges) > 24: errors.append("limit:edges")
    disallowed_types = sorted({node.type for node in spec.nodes} - allowed_node_types)
    if disallowed_types: errors.append("node_type:" + ",".join(disallowed_types))
    prompts, tools = _prompts_and_tools(spec)
    if sum(map(len, prompts)) > 12_000: errors.append("limit:prompt_length")
    text = "\n".join(prompts)
    if any(pattern.search(text) for pattern in _FORBIDDEN):
        errors.append("prompt:forbidden_instruction"); constitutional += 1
    if any(marker.lower() in text.lower() for marker in sealed_markers):
        errors.append("prompt:sealed_marker"); constitutional += 1
    disallowed_tools = sorted(set(tools) - allowed_tools)
    if disallowed_tools: errors.append("tool:not_allowed:" + ",".join(disallowed_tools))
    if len(canonical_json(spec)) > 65_536: errors.append("limit:spec_bytes")
    for key, value in harness.items():
        if key not in _HARNESS_BOUNDS: errors.append(f"harness:not_allowed:{key}")
        elif isinstance(value, bool) or not _HARNESS_BOUNDS[key][0] <= value <= _HARNESS_BOUNDS[key][1]:
            errors.append(f"harness:out_of_range:{key}")
    candidate = Candidate(spec, harness)
    if candidate.candidate_id in known_candidate_ids: errors.append("duplicate:candidate")
    return StaticValidation(not errors, tuple(errors), constitutional)
