# Agentic deterministic quality gate

The CI quality gate runs the reviewed routing and guardrail JSONL golden datasets
through the application's deterministic preflight implementation.

## Run locally

From the repository root:

```bash
cd backend
python scripts/run_agentic_quality_gate.py
```

The command emits a JSON report to stdout and returns:
- `0` when both suites meet the exact-match threshold.
- `1` when either suite fails the threshold.

## Options

```bash
python scripts/run_agentic_quality_gate.py \
  --min-exact-match 0.95 \
  --output artifacts/agentic-quality-gate.json
```

Optional dataset paths can be supplied with `--routing-dataset` and
`--guardrail-dataset`. The default threshold is 0.95 and is bounded to
[0, 1]. The output reports suite totals, failed cases, exact-match scores,
and pass/fail status for each gate.

## Scope and limitations

This gate is deterministic and runs without external model/API calls. It checks
preflight input rails, policy decisions, intent, retrieval strategy, and risk
against curated expected results. It is a regression gate—not a substitute for
runtime retrieval evaluation, grounded-answer/citation scoring, load testing,
red-team testing, or production acceptance. Golden cases should be reviewed
when policy or routing behavior intentionally changes.
