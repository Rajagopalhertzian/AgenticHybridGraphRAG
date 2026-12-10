# HybridGraphRAG — System Architecture

This architecture is based on the implemented repository components. The **editable source diagram** is maintained in Eraser:
[Open System Architecture in Eraser](https://app.eraser.io/workspace/wEgeGSZ47vWUYA56hfTd?diagram=13bpwmT7UkD9ZFvXPvP8&layout=canvas) · [Ingestion and query sequence](https://app.eraser.io/workspace/wEgeGSZ47vWUYA56hfTd?diagram=cbMLC7T_DKfrPhN9ei4-&layout=canvas)

## Architecture overview

```mermaid
flowchart TB
    U["Workspace User"] --> UI["React + TypeScript / Vite<br/>Workspace · Upload · Chat · Graph · Evaluation"]
    UI --> API["FastAPI REST API<br/>JWT · workspace/document ACLs<br/>request IDs · Prometheus · rate limits"]

    subgraph Canonical["Canonical application data"]
        PG[("PostgreSQL 16<br/>Users · Workspaces · ACLs<br/>Documents · Chunks · Conversations<br/>Datasets · Evaluation · Audit")]
    FILES[("PDF file storage<br/>Compose upload mount<br/>Durable object storage required for cloud")]
    REDIS[("Redis 7 + RQ<br/>Ingestion / Evaluation queues")]
    PG --- FILES
    API <--> PG
    API <--> REDIS
    REDIS --> WORKER["RQ Worker"]
    WORKER --> PARSE["pypdf Parser + Chunker<br/>preserve page / source IDs"]
    PARSE --> PG
    WORKER --> EMB["FastEmbed"]
    EMB --> Q[("Qdrant<br/>Dense vectors + tenant/document payload")]
    WORKER --> EXTRACT["Graph entity / claim extraction"]
    EXTRACT --> N[("Neo4j<br/>Entities · Claims · Relations<br/>Document/chunk provenance")]
    WORKER --> PG
    WORKER --> Q
    WORKER --> N
    FILES --> WORKER
    end

    subgraph Query["Question answering — synchronous request/response"]
        API --> AUTH["Resolve accessible indexed<br/>document IDs (ACL scope)"]
        AUTH --> V["Qdrant Dense Retrieval"]
        AUTH --> B["BM25 Lexical Retrieval"]
        AUTH --> G["Neo4j Bounded Graph Retrieval"]
        V --> F["Rank fusion (RRF)<br/>+ graph evidence selection"]
        B --> F
        G --> F
        F --> VALIDATE["Validate evidence against live SQL<br/>chunk + document + workspace + ACL<br/>discard stale / unauthorized sources"]
        VALIDATE --> PROMPT["Grounded evidence prompt"]
        PROMPT --> GROQ["Groq LLM"]
        GROQ --> SAVE["Persist conversation + trace in PostgreSQL"]
        SAVE --> API
        API --> UI
    end

    subgraph Evaluation["Offline / asynchronous evaluation"]
        DATA["Versioned Golden Dataset"]
        DATA --> EQ["RQ Evaluation Job"]
        EQ --> MODES["Vector · Graph · Hybrid per case"]
        MODES --> METRICS["Precision@K · Recall@K · MRR · nDCG<br/>Graph coverage · RAGAS judge metrics"]
        METRICS --> PG
        METRICS -. judge / embeddings .-> GROQ
        METRICS -. embeddings .-> EMB
        UI --> DATA
        UI --> EQ
    end

    subgraph Deployment["Runtime topology"]
        COMPOSE["Docker Compose<br/>API · Worker · PostgreSQL · Redis<br/>Qdrant · Neo4j · Frontend"]
        MODAL["Modal API + Modal Worker<br/>connect to external persistent stores<br/>and configured secrets"]
    end
    API -. deployed as .-> COMPOSE
    WORKER -. deployed as .-> COMPOSE
    API -. cloud entrypoint .-> MODAL
    WORKER -. cloud entrypoint .-> MODAL
```

## Component responsibilities

| Layer | Components | Role |
|---|---|---|
| Frontend | React, TypeScript, Vite | Workspace, document, chat, graph and evaluation interfaces |
| API | FastAPI | REST orchestration, request validation, authentication and authorization |
| Source of truth | PostgreSQL + SQLAlchemy/Alembic | Canonical users, workspace membership, ACLs, document/chunk content, conversations and evaluation records |
| Async jobs | Redis + RQ | Ingestion/evaluation queues, retries and startup job reconciliation |
| Document processing | pypdf + chunker | Extract PDF text and chunk it with page/source lineage |
| Embeddings | FastEmbed | Local dense-vector generation |
| Dense search | Qdrant | Similarity search with workspace/document metadata filters |
| Lexical search | BM25 | Exact-term, identifier and lexical matching |
| Graph retrieval | Neo4j | Source-linked entities, claims and bounded relational traversal |
| Generation | Groq | Generate responses from validated evidence |
| Evaluation | Golden Dataset + RAGAS / deterministic metrics | Compare Vector, Graph and Hybrid retrieval, persist case-level evidence and scores |
| Observability | Structured logs, request IDs, Prometheus, Redis rate limiter | Diagnostics and operational metrics |

## Trust and consistency boundaries

- PostgreSQL is the canonical source for document/chunk lifecycle and permissions. Qdrant and Neo4j are **derived indexes**.
- Every retrieval mode must use the same workspace and authorized-document scope.
- Graph claims and retrieved chunk references are validated against live SQL source records before being used as answer evidence.
- SQL, Qdrant and Neo4j do not share a distributed transaction. Ingestion status, retry/reconciliation and re-index cleanup handle partial writes; documents are queryable only after successful indexing.
- Local Compose uses a persistent uploads mount. Modal production needs durable external file storage; ephemeral container files are not durable.
- Chat currently uses request/response generation rather than token streaming.

## Related implementation

See [Architecture notes](../ARCHITECTURE.md), [README](../../README.md), `docker-compose.yml`, `backend/app/services/`, `backend/app/api/`, `backend/app/worker.py`, `modal_app.py` and `modal_worker.py`.

> This diagram represents the repository's current architecture and marks cloud object storage as a production requirement, not as an already-integrated storage service.
