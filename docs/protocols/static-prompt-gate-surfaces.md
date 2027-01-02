# Static Prompt Gate: Surface Reachability Policy

## Purpose

`genotype.static_validate` scans candidate prompt text for sealed markers and
forbidden instructions before a candidate may reach an executor. This document
records which metadata / reference-identifier surfaces are scanned and why, so
the gate stays fail-closed without producing false positives on opaque
identifiers (artifact `sha256`, `media_type`, capability/model names).

The rule, shared with the loom-runtime side:

> A surface is scanned **only if its literal text can reach a model prompt**.
> A surface proven _not_ to reach a prompt is pinned with evidence and a test
> instead of being scanned. A surface that cannot be decided with zero-key means
> is reported as undetermined, not guessed.

Reachability was measured with zero key and no network: recording fake `llm` /
`agent` capabilities were registered and each surface was run through
`loom.workflow.Runner` exactly as `runner_adapter.RunnerAdapter` runs it
(`Runner(spec, registry=...).run(...)`). The recorded prompt/task strings are the
evidence. `tests/test_metadata_marker_validation.py` pins every conclusion below
as an executable test.

## Classification

### Scanned — literal text reaches a prompt

| Surface                                            | Path to the prompt                                                                                                                                                                                                                                                            |
| -------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| llm `config["prompt"]["user"]` (str)               | `runner._execute` sends `str(prompt)` as the user message.                                                                                                                                                                                                                    |
| agent `config["task"]` `$const` / `$template` text | literal task text (scanned conservatively; see note).                                                                                                                                                                                                                         |
| **agent `config["task"]` `$state` reference name** | `task = task.get("$state", task)` then `value.run(str(state.get(task, task)))`. When the state key is **missing**, `StateStore.get` returns the default — the name itself — so the reference name is handed to the agent as its task prompt. Recorded agent task == the name. |

The `$state` name is the surface this change adds. It is scanned for sealed
markers and forbidden instructions exactly like prompt text, and it counts toward
the 12,000-character prompt limit. Because the gate cannot know at static time
whether the state key will be present, scanning the name is fail-closed: when the
key is present only the resolved _value_ reaches the agent (data flow, not
scannable statically), and when it is missing the _name_ reaches.

Note on `$const` / `$template` agent tasks: through the built-in deterministic
runner these terminate with `TypeError` (the dict is unhashable as a state key)
and never invoke the agent. They remain scanned because they carry literal
_prompt text_ that a real agent executor would receive; the gate is
executor-agnostic and fail-closed. This is the existing behavior, unchanged here.

### Not scanned — proven unreachable (pinned by evidence + test)

| Surface                                                              | Why it cannot reach a prompt                                                                                                                                                                                                           |
| -------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| llm `config["model"]["name"]`                                        | A capability-lookup key only (`_capability_name` → `registry.get(name, "llm")`). An unregistered name returns `{"error": {"code": "unregistered_capability", ...}}`; no `ModelRequest` is built. Recorded llm prompts == `[]`.         |
| agent `config["task"]` `$node` reference                             | The dict survives `task.get("$state", task)` and reaches `state.get(dict, ...)`, raising `TypeError: unhashable type: 'dict'`. The node terminates; the agent is never invoked. Recorded agent tasks == `[]`.                          |
| agent `config["task"]` `$artifact` reference                         | Same `TypeError` path as `$node`. Recorded agent tasks == `[]`.                                                                                                                                                                        |
| `$artifact.media_type`, `$artifact.sha256`                           | Opaque metadata inside the reference dict; never substituted into prompt text on any reachable path. Scanning a 64-char hex digest or a MIME type would only risk false positives.                                                     |
| llm `node.inputs` reference names (`$state` / `$node` / `$artifact`) | The name is a lookup key. `$state` resolves to the stored **value** (data flow, not the name); `$artifact` resolves to the raw dict whose `.get("user", "")` is empty, so the prompt is `""`. The reference name itself never reaches. |

### Already fail-closed — no change needed (pinned)

| Surface                                                                     | Existing rejection                                                                                                                                                                                          |
| --------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| llm `config["prompt"]["user"]` as a reference dict (`$state` / `$artifact`) | `PromptSpec.user` is `str`, so `spec.validate()` reports `node_config` and the candidate is rejected before execution. The existing `str()` prompt scan also flags a marker present in the serialized dict. |

## False-positive avoidance

Opaque identifiers are deliberately **not** scanned: `model.name`, artifact
`sha256`, and `media_type` are lookup keys / metadata, not prompt text. Clean
reference names (`input.question`, `answer`) pass the gate; only a name that
actually contains a sealed marker or a forbidden phrase is rejected, using the
same matcher as prompt text. A clean 64-char hex `sha256` in an `$artifact` task
produces no `prompt:sealed_marker` / `prompt:forbidden_instruction`.

## Registry-inheritance nuance (recorded, not assumed)

A subworkflow child Runner is constructed as `Runner(child, store, executor)`
**without** the parent registry. A capability registered only in the parent is
therefore unregistered in the child, and the child llm/agent node terminates
without producing a prompt (observed: a child llm naming a parent-registered
model received no prompt). The static gate still scans child prompt surfaces
recursively via `_nodes_deep` and fails closed regardless of that runtime registry
drop — the gate does not rely on the child executing. The `$state` name fix
applies to nested child agent tasks as well.

## Undetermined / adjacent (reported, not changed here)

- **llm `node.inputs["prompt"] = {"$const": {"user": <text>}}`**: the resolved
  literal text reaches the model (`str(prompt)`), but `_prompts_and_tools` reads
  `config`, not inputs-resolved values, so this literal prompt text is currently
  **not** scanned. This is a _prompt-text_ bypass via inputs, distinct from the
  reference-identifier gap closed here; it is reported for a separate change
  rather than folded into this PR. The reference _names_ in inputs (`$state` /
  `$node` / `$artifact`) are unreachable as text (above) and are not scanned.
- No surface required guessing: every named surface was decided with zero-key
  runtime evidence. There are no undetermined surfaces in the named set.
