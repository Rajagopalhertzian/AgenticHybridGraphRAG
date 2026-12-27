# Quality and Production Readiness

This repository already contains separate routing, retrieval, RAGAS, and agentic guardrail mechanisms. This guide gives a deterministic quality gate and a staged path to production readiness without conflating test fixtures with a human-reviewed production golden set.

## Deterministic quality suite

Run from repository root (Windows CMD):

```cmd
python scripts/run_quality_suite.py
```

It evaluates:
- intent/strategy/risk routing against `backend/evaluation/golden_routing.jsonl`;
- ranking and citation correctness against `backend/evaluation/golden_retrieval.jsonl`;
- input rail, planner, and policy decisions against `backend/evaluation/golden_guardrails.jsonl`.

The report is written to `artifacts/quality-suite.json`. These evaluations are deterministic and suitable for CI. The current guardrail dataset is a small regression fixture, not an exhaustive security benchmark.

## Establish a baseline and detect regressions

After reviewing the current deterministic report:

```cmd
python scripts/run_quality_suite.py --write-baseline
```

This writes `backend/evaluation/quality_baseline.json`. Commit that file only after reviewing its values.

Compare a future report:

```cmd
python scripts/run_quality_suite.py --baseline backend/evaluation/quality_baseline.json
```

The default allowed drop is 0.02 absolute score. Use `--allowed-drop` to change the tolerance. A non-zero exit code (2) indicates a regression.

Baseline comparisons only compare common numeric dotted metric paths. Higher-is-better is the default; lower-is-better metric names must be explicitly configured in code.

## Model-judged RAGAS

RAGAS calls an external evaluator provider and is intentionally opt-in:

```cmd
python scripts/evaluate_ragas.py --run
```

Review `backend/evaluation/golden_ragas.jsonl` before interpreting scores. The current three rows are smoke-test examples, not statistical evidence. Expand with actual project documents, expert-authored references, answerable and unanswerable cases, multi-hop relationship questions, ACL-aware cases, and noisy/conflicting contexts. Do not fabricate ground truth or use model-generated references without human review.

RAGAS results are model-judge-dependent; compare trends under the same provider/model/embedding configuration and record the versions. Analyze low-scoring cases and retain judge explanations:

\`\`\`cmd
python scripts/analyze_ragas_report.py --report artifacts/ragas-evaluation.json --threshold 0.70
\`\`\`

The analyzer writes \`artifacts/ragas-analysis.json\` and groups low-scoring case IDs by metric. Use the judge reason as a triage hint, not as an unquestioned ground-truth diagnosis.

## Security and guardrail evaluation scope

The deterministic cases exercise:
- normalization, empty/oversized/control-character input handling;
- prompt-injection marker risk tagging (the text remains untrusted and is not elevated);
- secret-disclosure request refusal;
- action/tool request refusal (this deployment is read-only);
- intent/strategy/risk consistency.

A focused SQLite-backed unit suite in `backend/tests/test_tenant_isolation.py` checks the workspace/document authorization matrix: non-member denial, workspace-member read access, restricted-document grants (`read`, `write`, `admin`), uploader access, workspace-owner access, and rejection of write attempts without a grant. A second SQLite-backed test suite in `backend/tests/test_retrieval_acl_validation.py` covers the retrieval evidence boundary: vector payload text/metadata spoofing, cross-workspace candidates, allowlist exclusion, non-indexed sources, duplicate chunk IDs, mismatched graph document/chunk identifiers, and canonical graph excerpt reconstruction. These are helper-level authorization regressions; they do not prove API-route, vector-store, graph-store, or deployed tenant isolation end to end. They do not replace penetration testing, adversarial red teaming, authorization integration tests, or review of actual tool implementations. The retrieval service must continue to enforce canonical workspace and document ACLs server-side.

## Completion checklist

- [x] Deterministic routing evaluation
- [x] Deterministic retrieval ranking/citation evaluation
- [x] Guardrail and policy evaluation dataset + evaluator
- [x] Per-case expected/actual report and exact-match outcomes
- [x] Reusable numeric regression comparator
- [x] Local suite runner and CI test coverage
- [ ] Human-reviewed, representative 50–100+ question RAGAS golden dataset
- [ ] Baseline report generated and committed after review
- [x] Unit-level workspace/document ACL authorization matrix
- [x] Unit-level vector and graph evidence ACL/canonicalization checks
- [ ] Live-system load, latency, tenant isolation, and red-team validation
- [ ] Production deployment controls, alerting, and operational SLO sign-off
