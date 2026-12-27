"""Read-only MCP adapter over the canonical application services.

HTTP requests authenticate with a workspace-scoped MCP JWT issued by the authenticated REST token-exchange endpoint.
For stdio, provide that workspace-scoped token as MCP_ACCESS_TOKEN in the server process environment.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator, Literal

from jose import JWTError, jwt
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal
from app.models.entities import User, WorkspaceMember
from app.schemas import ChatRequest
from app.services.query_service import query_service


def _bearer_token(ctx: Context) -> str:
    request = ctx.request_context.request
    if request is None:
        # stdio has no HTTP request headers. The token is configured by the local
        # MCP host process, never supplied as a tool argument.
        return os.getenv("MCP_ACCESS_TOKEN", "").strip()

    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    # Never fall back to the process token for an HTTP request. Doing so would
    # let callers without credentials inherit a configured stdio identity.
    return ""


@contextmanager
def _authenticated_session(ctx: Context) -> Iterator[tuple[Session, User, str]]:
    token = _bearer_token(ctx)
    if not token:
        raise ValueError("Authentication required. Send a workspace-scoped MCP bearer token.")
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=["HS256"])
        user_id = payload.get("sub")
        workspace_id = payload.get("workspace_id")
        token_use = payload.get("token_use")
    except (JWTError, ValueError):
        raise ValueError("Invalid or expired application bearer token.") from None
    if not user_id or not workspace_id or token_use != "mcp":
        raise ValueError("A workspace-scoped MCP token is required.")
    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        membership = db.scalar(select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        ))
        if not user or not membership:
            raise ValueError("Invalid or expired application bearer token.")
        yield db, user, workspace_id
    finally:
        db.close()


_allowed_hosts = [value.strip() for value in settings.mcp_allowed_hosts.split(",") if value.strip()]
_allowed_origins = [
    value.strip()
    for value in settings.cors_origins.split(",")
    if value.strip()
]
transport_security = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=_allowed_hosts,
    allowed_origins=_allowed_origins,
)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    openWorldHint=False,
)

mcp = FastMCP(
    "AgenticHybridGraphRAG",
    instructions=(
        "Read-only tools for querying an authenticated AgenticHybridGraphRAG workspace. "
        "All workspace and document access is checked by the application. "
        "Never request or accept user IDs, tenant IDs, or access tokens as tool arguments."
    ),
    host="0.0.0.0",
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    transport_security=transport_security,
)


def _validate_query_arguments(
    top_k: int, graph_depth: int, document_ids: list[str] | None
) -> None:
    # bool is a subclass of int in Python; reject it explicitly at this trust boundary.
    if type(top_k) is not int or not 1 <= top_k <= 12:
        raise ValueError("top_k must be an integer from 1 to 12.")
    if type(graph_depth) is not int or not 1 <= graph_depth <= 2:
        raise ValueError("graph_depth must be an integer from 1 to 2.")
    if document_ids is None:
        return
    if type(document_ids) is not list or len(document_ids) > 100:
        raise ValueError("document_ids must be a list containing at most 100 entries.")
    if any(type(document_id) is not str or not document_id.strip() for document_id in document_ids):
        raise ValueError("document_ids must contain only non-empty strings.")

@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
def ask_knowledge_base(
    question: str,
    top_k: int = 6,
    retrieval_mode: Literal["vector", "graph", "hybrid"] = "hybrid",
    graph_depth: int = 2,
    document_ids: list[str] | None = None,
    ctx: Context = None,
) -> dict:
    """Answer a question using only evidence the authenticated user may access.

    The workspace is embedded in the authenticated MCP token, not supplied by the caller.
    """
    _validate_query_arguments(top_k, graph_depth, document_ids)
    request = ChatRequest(
        question=question,
        top_k=top_k,
        retrieval_mode=retrieval_mode,
        graph_depth=graph_depth,
        document_ids=document_ids,
    )
    with _authenticated_session(ctx) as (db, user, workspace_id):
        result = query_service.execute(
            db,
            workspace_id=workspace_id,
            user=user,
            request=request,
            persist_conversation=False,
        )
        response = result.model_dump(mode="json")
        response["citations"] = response["citations"][:32]
        response["graph_evidence"] = response["graph_evidence"][:20]
        trace = response.get("retrieval_trace", {})
        response["retrieval_trace"] = {
            key: trace.get(key)
            for key in (
                "mode", "final_context_sources", "estimated_context_tokens",
                "query_plan", "policy_reason", "latency_ms",
            )
        }
        return response


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
def retrieve_evidence(
    question: str,
    top_k: int = 6,
    retrieval_mode: Literal["vector", "graph", "hybrid"] = "hybrid",
    graph_depth: int = 2,
    document_ids: list[str] | None = None,
    ctx: Context = None,
) -> dict:
    """Retrieve bounded, authorized source excerpts without calling the answer model."""
    _validate_query_arguments(top_k, graph_depth, document_ids)
    request = ChatRequest(
        question=question,
        top_k=top_k,
        retrieval_mode=retrieval_mode,
        graph_depth=graph_depth,
        document_ids=document_ids,
    )
    with _authenticated_session(ctx) as (db, user, workspace_id):
        return query_service.retrieve_evidence(
            db, workspace_id=workspace_id, user=user, request=request
        )


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
def get_document_metadata(document_id: str, ctx: Context = None) -> dict:
    """Get allowlisted metadata for a document the authenticated user can read."""
    with _authenticated_session(ctx) as (db, user, workspace_id):
        return query_service.get_document_metadata(
            db, user=user, workspace_id=workspace_id, document_id=document_id
        )


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
def get_document_excerpt(
    document_id: str,
    page_number: int | None = None,
    max_chars: int = 3000,
    ctx: Context = None,
) -> dict:
    """Read at most 5,000 characters from indexed chunks of an authorized document."""
    with _authenticated_session(ctx) as (db, user, workspace_id):
        return query_service.get_document_excerpt(
            db,
            user=user,
            workspace_id=workspace_id,
            document_id=document_id,
            page_number=page_number,
            max_chars=max_chars,
        )


# Build the mounted ASGI endpoint once; the host FastAPI lifespan starts its session manager.
mcp_http_app = mcp.streamable_http_app()


# Local MCP clients launch this module over stdio. The HTTP endpoint is mounted
# into the main FastAPI application at /mcp.
if __name__ == "__main__":
    mcp.run(transport="stdio")
