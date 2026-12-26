# Changelog

## Unreleased

- R1 boundary integration (lane `chengyingshe/boundary-hook`): new `GovernedBoundary` adapter
  (`loom_evolve.boundary`) routes candidate admission, submission journaling and promotion through
  the runtime-enforced `loom.workflow.governance.SpecBoundary`; sealed-eval helpers
  (`sealed_commitment` / `verify_sealed_commitment` / `sanitized_failure`) now delegate to
  `loom.workflow.SealedEval`. `CascadeEvaluator` accepts an optional `boundary`; when attached,
  constitutional candidates are rejected by the runtime before any executor call.
- Requires a `loom-runtime` release that ships `loom.workflow.governance`
  (loom PR #3, expected 0.0.13); dependency bump follows that release.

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
