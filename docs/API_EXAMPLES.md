# API examples

Register:
```bash
curl -X POST http://localhost:8001/api/v1/auth/register -H 'Content-Type: application/json' -d '{"email":"you@example.com","password":"a-long-password-123"}'
```

Create workspace:
```bash
curl -X POST http://localhost:8000/api/v1/workspaces -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"name":"Enterprise Knowledge Base"}'
```

Upload:
```bash
curl -X POST http://localhost:8000/api/v1/workspaces/$WORKSPACE_ID/documents -H "Authorization: Bearer $TOKEN" -F 'file=@architecture.pdf'
```

Ask:
```bash
curl -X POST http://localhost:8000/api/v1/workspaces/$WORKSPACE_ID/chat -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"question":"Summarize the architecture decisions","top_k":6}'
```

## Retrieval modes and selected sources

```bash
curl -X POST http://localhost:8001/api/v1/workspaces/$WORKSPACE_ID/chat \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"question":"How are the components related?","top_k":8,"retrieval_mode":"hybrid","graph_depth":2,"document_ids":[]}'
```

Set `retrieval_mode` to `vector`, `graph`, or `hybrid`. An empty document list means all documents the current user is authorized to read; a supplied list is validated server-side.

## Document lifecycle and dataset APIs

- `GET /api/v1/workspaces/{workspace_id}/documents` — stage/progress, page/chunk/token/entity/relation counts and indexing time.
- `POST /api/v1/documents/{document_id}/retry` or `/reindex` — enqueue a durable RQ job.
- `GET /api/v1/workspaces/{workspace_id}/graph?depth=2&q=entity` — graph claims with provenance.
- `POST /api/v1/workspaces/{workspace_id}/datasets` — create a Golden Dataset.
- `POST /api/v1/datasets/{dataset_id}/cases` — add a reviewed test case.
- `GET /api/v1/datasets/{dataset_id}/versions` — immutable dataset versions.
- `POST /api/v1/workspaces/{workspace_id}/evaluations` — queue a Vector/Graph/Hybrid run.
- `GET /api/v1/evaluations/{run_id}` and `/export?format=json|csv` — inspect/export results.

API readiness: `/health/ready`; metrics: `/metrics`.
