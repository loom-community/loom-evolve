# Changelog

## Unreleased

- R1 fix (bare-string agent task): `static_validate` now scans a bare-string
  agent `config["task"]` with the same matcher and 12,000-character limit as other
  prompt text, aligned with loom `governance._task_texts` (`isinstance(task, str) ->
[task]`). loom main PR #18 (`chengyingshe/agent-task-validate-align`, unreleased)
  types `AgentTask = ValueRef | str` and `AgentConfig._coerce_string_task` coerces a
  plain string to `{"$const": value}`, so a bare-string task becomes a legal genotype
  that `resolve_ref(str)` returns verbatim into `value.run(str(task))` → it reaches the
  agent. `_prompts_and_tools` previously handled only `isinstance(task, dict)`, so once
  PR #18 ships a sealed marker / forbidden instruction in a bare-string task would
  bypass static validation (`valid=True`). Under loom-runtime 0.0.13 `AgentConfig.task`
  is `ValueRef`, so `spec.validate()` already rejects this shape (`workflow:node_config`,
  a schema reason, not a marker reason); scanning it is a harmless conservative
  over-scan there — "conservative today, required once PR #18 ships", a not-yet-open but
  already-planted bypass closed pre-emptively. Different root cause recorded, not fixed:
  a bare string in `inputs["task"]` is rejected at `NodeBase` construction in both
  versions (`NodeBase.inputs: dict[str, ValueRef]`, unchanged by PR #18), so it never
  reaches and stays unscanned. Evidence and classification:
  `docs/protocols/static-prompt-gate-surfaces.md`, `tests/test_bare_string_task_validation.py`.

- R1 fix (artifact task granularity): `static_validate` now scans the agent-node
  `$artifact` task — both `config["task"]` and `inputs["task"]` — as the **whole
  serialized dict** (`str(task)` / `str(ref)`), matching loom-side PR #15's rule that
  the scan granularity is the actual text reaching the prompt. Under loom main (PR #9)
  `resolve_ref({"$artifact": ...})` returns the raw artifact dict and
  `value.run(str(task))` serializes the whole dict — artifact **name**, `media_type`,
  and `sha256` — into the agent prompt, so a sealed marker in the artifact name
  previously passed static validation (`valid=True`) and reached the agent. Under
  loom-runtime 0.0.13 the dict task raises `TypeError` and never reaches, so scanning
  it is a conservative over-scan there. This closes the version-dependent residual
  risk recorded in the inputs-path entry below. False positives are avoided by
  scanning only what reaches: a clean 64-char hex `sha256` and an ordinary artifact
  name contain no sealed marker / forbidden phrase and pass. The `$state` missing-key
  name fallback is annotated as **0.0.13-only** (loom main resolves a missing key to
  `None`); the #25 `$state` name scan is kept as a conservative over-scan, not removed.
  Evidence and classification: `docs/protocols/static-prompt-gate-surfaces.md`,
  `tests/test_artifact_task_validation.py`.

- R1 fix (inputs path): `static_validate` now scans literal prompt text carried by
  `node.inputs` — llm `inputs["prompt"]` (`$const` dict `user` / plain str, `$template`)
  and agent `inputs["task"]` (`$const` str, `$template`, `$const` dict) — for sealed
  markers and forbidden instructions, counting it toward the 12,000-character prompt
  limit. `runner._execute` merges `resolve_ref(node.inputs)` into `config` before reading
  `config["prompt"]` / `config["task"]`, so this literal text reaches the model/agent even
  though it is not in `config`; `_prompts_and_tools` previously read only `config`, so an
  inputs-resolved sealed marker passed static validation with zero constitutional
  violations and still reached the model. Same matcher and reachability rule as the
  reference-identifier fix below. Proven-unreachable inputs surfaces are pinned, not
  scanned: the `"system"` key of an inputs `$const` dict prompt (runtime reads only
  `prompt.get("user")`), `$artifact` (empty prompt), and `$state`/`$node` reference names
  (data flow). Conclusions are tagged by loom-runtime version: the llm inputs gap and fix
  apply to both 0.0.13 and loom main; agent `$const` dict tasks reach under loom main
  (PR #9) and are a conservative over-scan under 0.0.13; nested child prompts reach under
  loom main (PR #8) but are scanned fail-closed regardless. Recorded negative result
  (now closed by the artifact-task granularity entry above): under loom main an agent
  `$artifact` task serializes the artifact dict (incl. name) into the agent prompt.
  Evidence and classification: `docs/protocols/static-prompt-gate-surfaces.md`,
  `tests/test_inputs_prompt_validation.py`.

- R1 fix: `static_validate` now scans the agent-node `config["task"]` `$state` reference
  name for sealed markers and forbidden instructions (and counts it toward the
  12,000-character prompt limit). Zero-key runtime tracing through `loom.workflow.Runner`
  showed that when the referenced state key is missing, `runner._execute` falls back to the
  reference name itself (`state.get(task, task)`) and hands that name to the agent as its task
  prompt, so a sealed marker embedded in a `$state` name previously passed static validation
  with zero constitutional violations and still reached the agent. The fix is reachability-gated:
  surfaces proven _not_ to reach a prompt are deliberately not scanned and are pinned with
  evidence + tests instead — llm `config["model"]["name"]` (capability-lookup only, yields
  `unregistered_capability`, no model request), agent `$node`/`$artifact` tasks (the dict reaches
  `state.get(dict, ...)` and raises `TypeError` before the agent is invoked), `$artifact.media_type`
  / `$artifact.sha256` (opaque metadata), and llm `node.inputs` reference names (lookup keys; only
  resolved values or an empty prompt flow). This avoids false positives on opaque identifiers such
  as 64-char hex digests and model names. llm `prompt.user` reference dicts remain rejected by
  `node_config` validation. The scan recurses into subworkflow child agent tasks via `_nodes_deep`;
  the child Runner does not inherit the parent capability registry, but the gate fails closed
  regardless. 20 new zero-key regression tests (4 red→green for the reachable `$state` name, 16
  pinning unreachable/already-fail-closed/no-false-positive conclusions and runtime evidence).
  Surface classification and evidence: `docs/protocols/static-prompt-gate-surfaces.md`. Reported
  adjacent gap, not changed here: llm `node.inputs["prompt"] = {"$const": {"user": <text>}}` literal
  prompt text reaches the model but is not scanned (a prompt-text bypass via inputs, distinct from
  this reference-identifier gap).
- R1 fix: `static_validate` now descends into subworkflow `spec_ref` child specs, so nested
  llm prompts and agent task text meet the same sealed-marker, forbidden-instruction,
  prompt-length and tool-allowlist gates as top-level nodes. Previously `_prompts_and_tools`
  walked only `spec.nodes`, so a child prompt carried a sealed marker or a forbidden
  instruction through static validation with zero constitutional violations at every nesting
  depth tested (1–3), while identical top-level text was rejected. Traversal is iterative, so
  deep nesting cannot exhaust the recursion limit. Requires the operator to have added
  `subworkflow` to `allowed_node_types`; the default set still rejects the node type outright.
  16 new zero-key regression tests. Not demonstrated: that a nested child prompt reaches a
  model through loom-evolve's own executor — in local runs the child runner did not inherit
  the parent capability registry, so this entry claims only the static-validation fix.
- R1 fix: `static_validate` now also reads agent-node prompt text from `config["task"]`
  (`$const` / `$template`), the field `apply_patch(set_prompt)` writes for agent nodes.
  Previously only `config["prompt"]` was inspected, so an agent candidate could carry a
  sealed marker or a forbidden instruction through static validation with zero
  constitutional violations and still reach the executor; agent task text now also counts
  toward the 12,000-character prompt limit. 12 new zero-key regression tests. The runtime-side
  `SpecBoundary` check reached via `GovernedBoundary` still has the same gap; that belongs to
  loom-runtime and is not changed here.
- R7 fix: `RetentionPolicy` expiry and eviction now compare elapsed time between UTC
  instants (DST-safe; `timedelta.max`/`datetime.max` extremes no longer overflow),
  `retained`/`expired` outputs are deterministic regardless of input iteration order,
  and explicitly falsy `now`/`last_used_at` values are honored via `is None` checks;
  10 new zero-key regression tests.
- R2: task-cluster sensitivity analysis (`experiment_stats.cluster_sensitivity`) recomputes the
  paired difference and CI per task category and reports `verdict="uncertain"` when a stratum
  flips the pooled direction; `compare_arms(clusters=...)` accepts `task_id`→category labels and
  records `cluster_sensitivity=None` when they are absent. Added paired whole-task-cluster
  percentile bootstrap (`cluster_bootstrap`) alongside stratified recomputation; no real-model run.
  Hardened `cluster_bootstrap` after review: non-finite scores fail closed with `ValueError`,
  cluster labels and within-cluster differences are canonicalized before sampling so equivalent
  row permutations give identical results, and the upper CI order statistic is
  `ceil(0.975 * iterations) - 1` so any `iterations >= 1` keeps lower <= upper;
  `paired_bootstrap` and the pre-registered criteria are unchanged.
- R7: `ExperimentConfig.selection_mode="regularized"` opt-in integration with
  `EvolutionExperiment`; the default Pareto loop remains unchanged, and regularized
  selection stays a pure experiment decision without promotion or deployment authority.
  Added the opt-in `RetentionPolicy` primitive for bounded, expiring rule/memory entries;
  constitutional entries are protected and append-only archive history is unchanged.
- R2: budget-matched baseline arms (`baselines.py`): placebo / best-of-N / majority-vote /
  IID random / single-step, sharing the evolution accounting and boundary-submission path;
  `compare_arms` equal-cost comparison via `paired_bootstrap`. Pre-registration protocol draft
  in `docs/protocols/r2-baselines-preregistration.md` (no real-model run yet).
- R3: task-discrimination curation (`curation.py`): Easy/Optimizable/Impossible/Flaky
  classification with orthogonal flaky criteria; never relaxes `calibration_gates`.
- R4: GEPA-compatible adapter (`gepa_adapter.py`): `evaluate` + `make_reflective_dataset`
  with sanitized dev-only reflective data; duck-typed, no hard gepa dependency. Optional
  `base_candidate` now translates GEPA `dict[str, str]` candidates into governed `Candidate`
  objects for both evaluation and reflection; no real-model run.
- R5: matched selection ablation (`selection_ablation.py`) with greedy/random/MAP-Elites/island
  arms and fixed-pool/seed/budget fingerprints.
- R6: evaluation integrity primitives (`integrity.py`) for manifest commitments, journal digests,
  path containment, and proposer-context contamination categories.
- Public exports added for all three modules; 43 new deterministic tests (183 total).
- R2 real-model calibration attempt on 2026-12-26 was interrupted by the local Docker checker
  image pull blocking on `python:3.12-slim`; no model conclusion was recorded.
- R1 boundary integration (lane `chengyingshe/boundary-hook`): new `GovernedBoundary` adapter
  (`loom_evolve.boundary`) routes candidate admission, submission journaling and promotion through
  the runtime-enforced `loom.workflow.governance.SpecBoundary`; sealed-eval helpers
  (`sealed_commitment` / `verify_sealed_commitment` / `sanitized_failure`) now delegate to
  `loom.workflow.SealedEval`. `CascadeEvaluator` accepts an optional `boundary`; when attached,
  constitutional candidates are rejected by the runtime before any executor call.
- Requires `loom-runtime>=0.0.13` (ships `loom.workflow.governance`); dependency floor bumped.

## 0.0.1 — 2026-12-25

- Initial extraction of the RSI engine from `loom.extensions.rsi` (loom-runtime 0.0.11) into
  the independent `loom-evolve` package, per the three-layer split ADR
  (`loom/docs/design/loom-rsi-three-layer-split-20261225.md`).
- Lift-and-shift: engine, deterministic task suites + sandbox, zero-key example, contract tests,
  pre-registered M4/R2 experiment runners, and preserved negative-result evidence.
- Imports rebased to `loom_evolve`; framework imports (`loom.workflow`, `loom.extensions.registry`,
  `loom.core`) unchanged and resolved via the `loom-runtime` dependency.
- Governance still lives inside the engine for this first cut; refactor toward the runtime-enforced
  `loom.workflow.governance` boundary hook is tracked in `docs/roadmap.md` (R1).
- License Apache-2.0; local dev installs `loom-runtime` editable from `../loom`.
