# Static Prompt Gate: Surface Reachability Policy

## Purpose

`genotype.static_validate` scans candidate prompt text for sealed markers and
forbidden instructions before a candidate may reach an executor. This document
records which metadata / reference-identifier / inputs surfaces are scanned and
why, so the gate stays fail-closed without producing false positives on opaque
identifiers (artifact `sha256`, `media_type`, capability/model names).

The rule, shared with the loom-runtime side:

> A surface is scanned **only if its literal text can reach a model prompt**.
> A surface proven _not_ to reach a prompt is pinned with evidence and a test
> instead of being scanned. A surface that cannot be decided with zero-key means
> is reported as undetermined, not guessed.

The **scan granularity is the actual text that reaches the prompt** (aligned with
loom-side PR #15). When a reference resolves to a dict that is `str()`-ed into the
prompt, the whole serialized text is scanned — not a cherry-picked field. False
positives are avoided by scanning only what reaches, not by scanning less: a clean
64-char hex `sha256` and an ordinary artifact name contain no sealed marker or
forbidden phrase, so they pass even though they are part of the scanned text.

Reachability was measured with zero key and no network: recording fake `llm` /
`agent` capabilities were registered and each surface was run through
`loom.workflow.Runner` exactly as `runner_adapter.RunnerAdapter` runs it
(`Runner(spec, registry=...).run(...)`). The recorded prompt/task strings are the
evidence. loom-main-only behavior (PR #9 agent task resolution) is reproduced
faithfully from source with the real `resolve_ref` + a recording agent and labeled
as such. `tests/test_metadata_marker_validation.py` (reference identifiers),
`tests/test_inputs_prompt_validation.py` (inputs literal text), and
`tests/test_artifact_task_validation.py` (artifact task granularity) pin every
conclusion below as an executable test.

## Version applicability (read first)

The empirical conclusions below were measured against **loom-runtime 0.0.13**
(the PyPI release that `uv.lock` / CI resolve). loom `main` has merged fixes that
are **not yet released**, so some runtime behaviors differ. Each conclusion is
tagged; where 0.0.13 and loom main differ, the difference is stated. The static
gate is version-agnostic and fail-closed: it scans a surface if its literal text
can reach a prompt in _any_ supported runtime, and never relies on a runtime
quirk (a crash, a dropped registry) to decide that text is safe.

| loom main change                                                                                                                       | Effect on reachability                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| -------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| PR #8 — child Runner inherits parent Registry (`Runner(child, store, executor, self.registry)`)                                        | In 0.0.13 the child registry is dropped, so a child llm/agent naming a parent-registered capability is unregistered and produces no prompt. In loom main the child inherits the registry and the child prompt **does** reach. The gate scans child surfaces recursively either way.                                                                                                                                                                                                                                                       |
| PR #9 — agent task resolved with `resolve_ref` (`task = resolve_ref(config["task"], ...); value.run(str(task))`)                       | In 0.0.13 only `$state` is special-cased and any other dict task hits `state.get(dict)` → `TypeError`, so `$const`/`$template`/`$node`/`$artifact` dict tasks never invoke the agent. In loom main every legal task shape is resolved: `$const`/`$template` text reaches, `$node` output reaches (data flow), and `$artifact` resolves to the raw dict so `str(dict)` (including the artifact name/media_type/sha256) reaches the agent. A missing `$state` key resolves to `None` (`str(None)` == `"None"`), **not** the reference name. |
| PR #10 — `$template` regex fix; PR #11 — `{{path\|json}}`                                                                              | Affect template rendering of data-flow values, not whether literal template text reaches. The literal parts of a `$template` reach in both versions.                                                                                                                                                                                                                                                                                                                                                                                      |
| PR #18 — agent task shape aligned (`AgentTask = ValueRef \| str`; `AgentConfig._coerce_string_task` coerces str → `{"$const": value}`) | In 0.0.13 `AgentConfig.task: ValueRef` rejects a bare-string task (`node_config`). In loom main a bare string is a legal constant shorthand: `spec.validate()` accepts it and the runner resolves it verbatim into the agent prompt. `NodeBase.inputs` stays `dict[str, ValueRef]` (unchanged), so a bare string in `inputs["task"]` is still rejected at construction in both versions.                                                                                                                                                  |

The llm `inputs["prompt"]` → `config` merge and `prompt.get("user")` resolution are
**identical** in 0.0.13 and loom main, so the inputs literal-text gap and its fix
apply to both versions unchanged.

## Classification

### Scanned — literal text reaches a prompt

| Surface                                                                            | Path to the prompt                                                                                                                                                                                                                                                                                                                                                                                  | Versions                                                                           |
| ---------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| llm `config["prompt"]["user"]` (str)                                               | `runner._execute` sends `str(prompt)` as the user message.                                                                                                                                                                                                                                                                                                                                          | both                                                                               |
| agent `config["task"]` `$const` / `$template` text                                 | literal task text (scanned conservatively; see note).                                                                                                                                                                                                                                                                                                                                               | both (0.0.13 crashes before invoking the agent; loom main resolves and reaches)    |
| agent `config["task"]` `$state` reference name                                     | 0.0.13: `task.get("$state", task)` then `state.get(task, task)` returns the **name** when the key is missing, so the name reaches the agent. loom main: `resolve_ref` returns `None` for a missing key, so the name does **not** reach there; scanning it remains a conservative fail-closed choice.                                                                                                | name reaches in 0.0.13; conservative in loom main                                  |
| **llm `inputs["prompt"]` `$const` (dict `user` / plain str) and `$template` text** | `runner._execute` merges `resolve_ref(node.inputs)` into `config` before reading `config["prompt"]`, so this literal text reaches the model even though it is not in `config`. For a dict prompt only `"user"` is read.                                                                                                                                                                             | both                                                                               |
| **agent `inputs["task"]` `$const` str / `$template` text**                         | same inputs→config merge; the resolved str task reaches the agent via `state.get(task, task)` (0.0.13) / `resolve_ref` (loom main).                                                                                                                                                                                                                                                                 | both                                                                               |
| **agent `inputs["task"]` `$const` dict (inner `$const`/`$template`/`$state`)**     | scanned with the same semantics as a config task dict.                                                                                                                                                                                                                                                                                                                                              | reaches in loom main (PR #9); conservative over-scan in 0.0.13 (dict task crashes) |
| **agent `config["task"]` `$artifact` (whole serialized dict)**                     | loom main (PR #9): `resolve_ref($artifact)` returns the raw dict, `value.run(str(task))` serializes the WHOLE dict (name/media_type/sha256) into the agent prompt. Scan `str(task)` whole, matching loom PR #15. A clean digest/name has no marker/forbidden phrase → no false positive.                                                                                                            | reaches in loom main (PR #9); conservative over-scan in 0.0.13 (dict task crashes) |
| **agent `inputs["task"]` `$artifact` (whole serialized dict)**                     | same inputs→config merge, then the loom-main agent path serializes the artifact dict into the prompt. Scan `str(ref)` whole.                                                                                                                                                                                                                                                                        | reaches in loom main (PR #9); conservative over-scan in 0.0.13                     |
| **agent `config["task"]` bare `str`**                                              | loom main PR #18 types `AgentTask = ValueRef \| str` and `AgentConfig._coerce_string_task` coerces a plain string to `{"$const": value}`, so a bare-string task is legal; `resolve_ref(str)` returns it verbatim into `value.run(str(task))` → it reaches the agent. Scan the string with the same matcher / limit, aligned with loom `governance._task_texts` (`isinstance(task, str) -> [task]`). | reaches in loom main (PR #18); conservative over-scan in 0.0.13 (schema rejects)   |

The inputs surfaces, the agent `$artifact` task granularity, and the bare-string
config task are what the recent changes add. They are scanned for sealed markers
and forbidden instructions with the **same matcher** as config prompt text, and
they count toward the 12,000-character prompt limit. The inputs ref is a typed
`ValueRef` model, normalized with `model_dump(by_alias=True)` exactly as
`resolve_ref` does, so both typed refs and raw dicts are handled.

Note on the bare-string config task — **"conservative today, required once PR #18
ships"**: in 0.0.13 `AgentConfig.task` is typed `ValueRef`, so `spec.validate()`
already rejects a bare-string task with `workflow:node_config` (a _schema_ reason,
not a marker reason); the marker gate never scanned it. Scanning it now is harmless
under 0.0.13 (the shape is already schema-rejected) but **required** once loom main
PR #18 ships: the bare string then becomes a legal genotype that reaches the agent,
and without this scan a sealed marker / forbidden instruction in it would bypass
static validation (`valid=True`). This is a "not-yet-open but already-planted"
bypass, closed pre-emptively. Pinned by
`tests/test_bare_string_task_validation.py` (schema rejection, marker rejection,
loom-main reachability via the real `resolve_ref` + PR #18 coercion, clean-string
no-false-positive).

Note on `$const` / `$template` agent tasks (config or inputs dict): through the
built-in 0.0.13 runner these terminate with `TypeError` (the dict is unhashable as
a state key) and never invoke the agent. They remain scanned because they carry
literal _prompt text_ that a real agent executor — and loom main's resolved path —
would receive; the gate is executor-agnostic and fail-closed.

### Not scanned — proven unreachable (pinned by evidence + test)

| Surface                                                               | Why it cannot reach a prompt                                                                                                                                                                                                                                                                                                                                                                                                                        | Versions                 |
| --------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------ |
| llm `config["model"]["name"]`                                         | A capability-lookup key only (`_capability_name` → `registry.get(name, "llm")`). An unregistered name returns `{"error": {"code": "unregistered_capability", ...}}`; no `ModelRequest` is built. Recorded llm prompts == `[]`.                                                                                                                                                                                                                      | both                     |
| llm `inputs["prompt"]` `$const` dict `"system"` key (no `user`)       | runtime reads only `prompt.get("user", "")`; a dict with only `"system"` yields `""`. Recorded llm prompt == `""`. Scanning `"system"` would be a false positive.                                                                                                                                                                                                                                                                                   | both                     |
| llm `inputs["prompt"]` `$artifact`                                    | resolves to the raw artifact dict whose `.get("user", "")` is `""`; prompt is `""`.                                                                                                                                                                                                                                                                                                                                                                 | both                     |
| llm `inputs["prompt"]` `$state` / `$node` reference **names**         | the name is a lookup key; only the resolved **value** flows to the prompt (data flow, not statically scannable). The name itself never reaches.                                                                                                                                                                                                                                                                                                     | both                     |
| agent `config["task"]` `$node` reference                              | 0.0.13: dict reaches `state.get(dict)` → `TypeError`, agent never invoked. loom main: resolves to the node output (data flow); the reference name still does not reach as text.                                                                                                                                                                                                                                                                     | name unreachable in both |
| agent `inputs["task"]` bare `str` (different root cause)              | `NodeBase.inputs` is typed `dict[str, ValueRef]` in **both** 0.0.13 and loom main PR #18 (unchanged), so a bare string in `inputs["task"]` is rejected at `NodeBase` construction (`ValidationError`) and never reaches the agent. This is an inputs-typing matter, **not** the agent-task-shape alignment (PR #18 only changes `AgentConfig.task`), so it is recorded, not fixed. Pinned by `test_inputs_bare_string_not_constructible_in_0_0_13`. | unreachable in both      |
| `$artifact.media_type`, `$artifact.sha256` **in the llm prompt slot** | opaque metadata; never substituted into llm prompt text (the llm `$artifact` prompt resolves to a dict whose `.get("user","")` is `""`). Not scanned as a separate target. (In the **agent task** slot the whole artifact dict — digest included — _is_ scanned as `str(task)` because it reaches the agent; a clean digest produces no false positive. See the Scanned table.)                                                                     | both                     |

### Already fail-closed — no change needed (pinned)

| Surface                                                                     | Existing rejection                                                                                                                                                                                          |
| --------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| llm `config["prompt"]["user"]` as a reference dict (`$state` / `$artifact`) | `PromptSpec.user` is `str`, so `spec.validate()` reports `node_config` and the candidate is rejected before execution. The existing `str()` prompt scan also flags a marker present in the serialized dict. |

## False-positive avoidance

False positives are avoided by scanning **only the text that actually reaches a
prompt**, at the granularity that reaches — not by scanning less. Opaque identifiers
that provably do not reach a prompt are not scanned as separate targets:
`model.name` (capability lookup), and artifact `sha256`/`media_type` in the **llm
prompt slot** (resolves to `""`). Clean reference names (`input.question`, `answer`)
and clean inputs literal text pass the gate; only text that actually contains a
sealed marker or a forbidden phrase is rejected, using the same matcher as prompt
text. The `"system"` key of an inputs `$const` dict prompt is not scanned because it
provably does not reach the model.

Where opaque metadata **does** reach a prompt — the agent `$artifact` task under
loom main, serialized whole as `str(dict)` — it is scanned as part of that whole
text. This does not cause false positives: a clean 64-char hex `sha256` and an
ordinary artifact name contain no sealed marker and no forbidden phrase, so they
pass (pinned by `test_clean_digest_and_ordinary_name_no_false_positive`). The
forbidden-phrase matcher operates on word/phrase patterns, not hex substrings.

## Registry-inheritance nuance (version-dependent)

In **0.0.13** a subworkflow child Runner is constructed as
`Runner(child, store, executor)` **without** the parent registry, so a capability
registered only in the parent is unregistered in the child and the child llm/agent
node terminates without producing a prompt (observed: a child llm naming a
parent-registered model received no prompt). In **loom main (PR #8)** the child
inherits the parent registry (`Runner(child, store, executor, self.registry)`), so
the child prompt does reach. The static gate scans child prompt surfaces
recursively via `_nodes_deep` and fails closed regardless of the runtime registry
behavior — it does not rely on the child executing. The `$state` name fix, the
inputs literal-text fix, and the agent `$artifact` task fix all apply to nested
child nodes.

## Version caveats and closed residual risk

- **loom main agent `$artifact` task — now scanned (closed)**: with PR #9, an agent
  `config["task"]` or `inputs["task"]` of `{"$artifact": ...}` resolves to the raw
  artifact dict and `value.run(str(task))` serializes the whole dict — including
  the artifact **name**, `media_type`, and `sha256` — into the agent prompt. In
  0.0.13 this path crashes (`TypeError`) and never reaches. The earlier residual
  risk (a marker in the artifact name reaching an agent unflagged) is **closed by
  scanning `str(task)` / `str(ref)` whole**, matching loom-side PR #15's granularity
  ("the whole serialized dict is the text that reaches the model"). This is a
  conservative over-scan under 0.0.13 (where the path crashes) and a real guard
  under loom main. A clean 64-char hex digest and an ordinary artifact name contain
  no marker/forbidden phrase, so they pass — pinned by
  `tests/test_artifact_task_validation.py::test_clean_digest_and_ordinary_name_no_false_positive`.
- **`$state` name fallback is 0.0.13-only (conservative over-scan under loom main)**:
  in 0.0.13 a missing `$state` task key falls back to the reference **name**
  (`state.get(task, task)`), which reaches the agent. loom main (PR #9) resolves a
  missing `$state` key to `None` (`value.run(str(None))` → `"None"`), so the name no
  longer reaches there. The gate **keeps** scanning the `$state` name across versions
  as a conservative fail-closed over-scan; the #25 protection is not removed. Pinned
  by `tests/test_artifact_task_validation.py::test_state_missing_key_none_under_loom_main_but_gate_conservative`.

## Undetermined

No surface required guessing: every named surface was decided with zero-key
runtime evidence (tagged by version). There are no undetermined surfaces in the
named set. The inputs literal-text gap previously listed here as adjacent is now
closed by this change.
