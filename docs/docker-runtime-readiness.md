# Docker runtime readiness

Compose now defines container health checks for PostgreSQL, Redis, Qdrant,
Neo4j, the API, and the frontend. Startup dependencies use healthy conditions
where the dependent service requires a ready upstream, rather than treating
container creation as readiness.

## Start and inspect

From the repository root:

```bash
copy .env.example .env
docker compose up --build -d
docker compose ps
```

On Windows PowerShell, use `Copy-Item .env.example .env` instead of `copy`
if your shell requires the explicit cmdlet.

The API container health check uses `/health/live` to verify the process is
serving. For complete dependency readiness, run the repository smoke checks:

```bash
python scripts/smoke_check.py --base-url http://localhost:8001
```

Readiness expects database, Redis, Qdrant, and Neo4j connectivity. A liveness
success alone does not mean the application can execute knowledge queries.

## CI validation

The CI workflow includes `docker compose config --quiet` after copying the
sample environment file. This catches Compose schema/configuration errors
without pulling images or starting dependent services.

## Scope

Health checks improve startup sequencing and operator visibility. They are not
a substitute for a full containerized end-to-end run, workload testing, or
production credential hardening. The sample environment is development-only;
replace its credentials before deployment.
