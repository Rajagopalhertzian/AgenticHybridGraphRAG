# Phase 14 — Workspace feedback analytics

The existing answer feedback endpoint records helpful/not-helpful ratings. This phase adds an aggregate workspace summary endpoint for evaluating user sentiment without exposing individual feedback identities or free-text reasons.

## Endpoint

`GET /api/v1/workspaces/{workspace_id}/feedback/summary?days=30`

- Requires authenticated workspace membership.
- `days` is bounded from 1 to 90 (default 30).
- Returns total helpful/not-helpful counts, helpful rate and daily aggregate counts.
- Does not return user IDs, message IDs, or feedback reason text.
- Workspace not found or non-member access returns 404.

## Example Windows CMD

```cmd
curl.exe -H "Authorization: Bearer %AGENTIC_RAG_ACCESS_TOKEN%" "http://localhost:8001/api/v1/workspaces/%AGENTIC_RAG_WORKSPACE_ID%/feedback/summary?days=30"
```

Interpretation: helpful_rate is helpful ratings divided by all recognized ratings in the selected window. This is a descriptive signal, not a direct answer-quality metric; combine it with reviewed golden datasets and RAGAS scores. Daily aggregates omit dates with no ratings.


## Frontend dashboard (Phase 15)

Open **Feedback analytics** from the workspace navigation. Select a 7-, 30-, or 90-day window to refresh the aggregate summary. The dashboard displays total ratings, helpful and not-helpful counts, helpful rate, and daily rating activity. It shows no individual identities or free-text feedback reasons. An empty reporting window is expected when no ratings were submitted.
