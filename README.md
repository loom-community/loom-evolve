# loom-evolve

[English](README.md) | [简体中文](README.zh-CN.md)

Governed scaffold evolution engine for [LOOM](https://github.com/loom-community/loom) — the
recursive self-improvement (RSI) experiment harness, extracted into an independent optimizer
library.

**Status: experimental research infrastructure, not a stable framework API.** Real-model
experiments (M4 / R2) produced *negative* results, preserved honestly in `evidence/`. This
package is maintained separately from the framework so it can iterate, be compared against
mainstream approaches, and absorb their strengths without dragging the stable runtime.

The package version is `0.0.1`; it is not published on PyPI and is installed from source.
It requires Python 3.11+ and `loom-runtime>=0.0.13,<0.1` — the release line that ships
`loom.workflow.governance` — plus `httpx>=0.27` and `pydantic>=2.5`.

## Architecture: mechanism / engine / decision

| Layer | Repo | License | Responsibility |
|---|---|---|---|
| Mechanism | `loom` (loom-runtime) | Apache-2.0 | Replayable journal, policy approval, hard budgets, self-modification boundary |
| Engine | `loom-evolve` (this repo) | Apache-2.0 | Patch algebra, proposers, cascade evaluation, Pareto/novelty selection, lineage, experiment protocol |
| Decision | `loom-agent` | GPL-3.0 | When/what to evolve, user data, opt-in, promotion UX, forgetting |

The constitutional layer (policy, budgets, evaluator, journal, sealed tasks, promotion gates)
is **non-evolvable** and enforced by the runtime. Promotion always requires a named human
approver; nothing auto-promotes or auto-deploys. See the architecture decision record in the
framework repo: `docs/design/loom-rsi-three-layer-split-20261225.md`.

`loom_evolve.boundary.GovernedBoundary` is the adapter that connects the engine to that
mechanism: candidate admission, submission journaling, and promotion all pass through
`loom.workflow.governance.SpecBoundary`, and sealed-eval helpers delegate to
`loom.workflow.SealedEval`. When a boundary is attached to `CascadeEvaluator`, constitutional
candidates are rejected by the runtime before any executor call.

For an explicit sealed run, create `IntegritySession.register(paths, root=..., journal=...)` and pass
it to `CascadeEvaluator`, `RunnerAdapter`, and `EvolutionExperiment`. The session verifies the
registered manifest before execution, records one redacted journal digest marker, and requires
journal verification before `build_report` writes output. Existing calls without a session keep
their local behavior. Manifest or journal tampering and out-of-order lifecycle calls raise
`IntegrityError` and produce no report.

## Install (local development)

```bash
git clone https://github.com/loom-community/loom-evolve.git
cd loom-evolve
uv sync --extra dev          # installs loom-runtime editable from ../loom via [tool.uv.sources]
```

`[tool.uv.sources]` expects a sibling `../loom` checkout for framework development. Published
installs resolve `loom-runtime` from PyPI instead.

## Quickstart (zero-key, deterministic)

```bash
LOOM_REAL_MODEL=0 PYTHONPATH=src uv run --no-sync python examples/rsi_spec_evolution.py
```

Runs all three proposal modes (reflective / random / crossover) through the real cascade with a
`ScriptedModel`; no API key required. With `LOOM_MODEL_API_KEY` / `OPENAI_API_KEY` (optional
`LOOM_MODEL_BASE_URL` / `LOOM_MODEL`) it uses a real model; `LOOM_REAL_MODEL=1` forces real mode.
Credentials never enter specs, state, journals, code, or logs.

## CLI

Run configuration is still a programmatic API; the CLI covers inspection and the human
promotion decision:

```bash
uv run --no-sync python -m loom_evolve report EXPERIMENT_DIR
uv run --no-sync python -m loom_evolve replay EXPERIMENT_DIR CANDIDATE_ID TASK_ID
uv run --no-sync python -m loom_evolve promote EXPERIMENT_DIR CANDIDATE_ID --by "named-human"
```

The installed package also exposes the same CLI as `loom-evolve`. `promote` accepts an optional
`--note` and records an approval only — it never deploys. `run --config` is a skeleton that exits
with an explicit message; construct `EvolutionExperiment` in code instead. For deterministic
recovery, `CascadeEvaluator(..., resume=True)` reuses an exact archive evaluation checkpoint
without invoking the executor and rechecks any referenced journal before accounting the cached
usage. The default `resume=False` keeps fresh-run semantics. `EvolutionExperiment` and a
`CascadeEvaluator` can be given the same `Governor`; the experiment rejects mismatched governors.
Cascade terminal outcomes (executor failure/cancellation, gate rejection, and checker failure) are
settled with their explicit status and retained as non-completed archive rows.

## Tests

```bash
uv run --no-sync pytest -q
uv run --no-sync ruff check .
```

Sandbox (code-repair) tests are Linux-only and skip on hosts without unprivileged user namespaces.
On macOS with the sibling `../loom` checkout, the current suite reports `183 passed, 3 skipped`.

## Layout

- `src/loom_evolve/` — engine (genotype, proposer, governor, evaluator, selector, archive, ledger, …)
- `src/loom_evolve/suites/` — deterministic task suites + isolated code-repair sandbox
- `src/loom_evolve/boundary.py` — adapter to the runtime-enforced self-modification boundary
- `src/loom_evolve/baselines.py`, `curation.py`, `gepa_adapter.py`, `selection_ablation.py`, `integrity.py` — budget-matched baselines, task curation, GEPA-compatible adapter, selection ablation, evaluation-integrity primitives
- `examples/` — executable zero-key specification
- `tests/` — contract tests (semantic end-states, not implementation snapshots)
- `scripts/` — pre-registered real-model experiment runners (M4, R2 including the full/probe
  variants, R3, R4), the Claude Code baseline runner, and the checker/verifier helpers
- `evidence/` — preserved negative-result artifacts (move ≠ delete), including
  `claude-code-baseline/` and the `rsi-*` runs
- `docs/` — [RSI reference](docs/rsi.md), [improvement roadmap](docs/roadmap.md) vs mainstream
  approaches, and pre-registration protocols under `docs/protocols/` (R2–R6)

## Documentation and ecosystem

- [Bilingual tutorial site](https://loom-community.github.io/docs/) — the RSI and loom-evolve
  guide is under *Extensions*; the Chinese version is under
  [中文文档](https://loom-community.github.io/docs/zh/).
- [`loom`](https://github.com/loom-community/loom) — the runtime that enforces governance
  (`pip install loom-runtime`).
- [`loom-agent`](https://github.com/loom-community/loom-agent) — the decision layer: opt-in,
  user data, promotion UX.
- [`loom-code`](https://github.com/loom-community/loom-code) — the governed Rust coding agent.
- [CHANGELOG.md](CHANGELOG.md) — release notes and the current unreleased research modules.

## License

Apache-2.0. Compatible one-way into GPL-3.0 applications (e.g. `loom-agent`); this package
stays permissive so `loom-code` and external users can reuse it.
