# loom-evolve

Governed scaffold evolution engine for [LOOM](https://github.com/loom-community/loom) — the
recursive self-improvement (RSI) experiment harness, extracted into an independent optimizer
library.

**Status: experimental research infrastructure, not a stable framework API.** Real-model
experiments (M4 / R2) produced *negative* results, preserved honestly in `evidence/`. This
package is maintained separately from the framework so it can iterate, be compared against
mainstream approaches, and absorb their strengths without dragging the stable runtime.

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

## Install (local development)

```bash
uv sync --extra dev          # installs loom-runtime editable from ../loom via [tool.uv.sources]
```

## Quickstart (zero-key, deterministic)

```bash
LOOM_REAL_MODEL=0 PYTHONPATH=src uv run --no-sync python examples/rsi_spec_evolution.py
```

Runs all three proposal modes (reflective / random / crossover) through the real cascade with a
`ScriptedModel`; no API key required. With `LOOM_MODEL_API_KEY` / `OPENAI_API_KEY` (optional
`LOOM_MODEL_BASE_URL` / `LOOM_MODEL`) it uses a real model; `LOOM_REAL_MODEL=1` forces real mode.
Credentials never enter specs, state, journals, code, or logs.

## Tests

```bash
uv run --no-sync pytest -q
uv run --no-sync ruff check .
```

Sandbox (code-repair) tests are Linux-only and skip on hosts without unprivileged user namespaces.

## Layout

- `src/loom_evolve/` — engine (genotype, proposer, governor, evaluator, selector, archive, ledger, …)
- `src/loom_evolve/suites/` — deterministic task suites + isolated code-repair sandbox
- `examples/` — executable zero-key specification
- `tests/` — contract tests (semantic end-states, not implementation snapshots)
- `scripts/` — pre-registered real-model experiment runners (M4 / R2)
- `evidence/` — preserved negative-result artifacts (move ≠ delete)
- `docs/` — reference + improvement roadmap vs mainstream approaches

## License

Apache-2.0. Compatible one-way into GPL-3.0 applications (e.g. `loom-agent`); this package
stays permissive so `loom-code` and external users can reuse it.
