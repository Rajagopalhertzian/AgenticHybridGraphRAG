import json
import time
import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agentic.orchestration import run_preflight, run_retrieval_workflow
from app.agentic.output import assess_evidence, bound_evidence_context, verify_generated_answer
from app.core.security import require_document_access
from app.core.observability import record_query_metrics
from app.models.entities import (
    AuditEvent, Chunk, Conversation, Document, Message, User, Workspace,
    WorkspaceMember,
)
from app.schemas import ChatRequest, ChatResponse, Citation
from app.services.generation import generate_answer
from app.services.graph_store import graph_search
from app.services.retrieval import query_entities, retrieve


class QueryService:
    """Canonical authorized query path shared by REST and future MCP adapters."""

    def execute(
        self,
        db: Session,
        *,
        workspace_id: str,
        user: User,
        request: ChatRequest,
        persist_conversation: bool = True,
    ) -> ChatResponse:
        from app.services.query_concurrency import query_concurrency_slot

        started = time.perf_counter()
        try:
            with query_concurrency_slot(user.id):
                response = self._execute_with_slot(
                    db, workspace_id=workspace_id, user=user, request=request,
                    persist_conversation=persist_conversation,
                )
        except Exception:
            record_query_metrics(
                mode=request.retrieval_mode, outcome="error",
                latency_seconds=time.perf_counter() - started,
            )
            raise
        trace = response.retrieval_trace or {}
        record_query_metrics(
            mode=trace.get("mode", request.retrieval_mode),
            outcome="success",
            latency_seconds=time.perf_counter() - started,
            sources=len(response.citations),
            context_tokens=trace.get("estimated_context_tokens", 0),
            answer_tokens=len(response.answer or "") // 4,
            quality=response.evidence_quality,
        )
        return response

    def _execute_with_slot(
        self,
        db: Session,
        *,
        workspace_id: str,
        user: User,
        request: ChatRequest,
        persist_conversation: bool = True,
    ) -> ChatResponse:
        started = time.perf_counter()
        preflight = run_preflight(
            request.question,
            requested_mode=request.retrieval_mode,
            requested_top_k=request.top_k,
            requested_graph_depth=request.graph_depth,
        )
        assessment = preflight["assessment"]
        if not assessment.allowed:
            raise HTTPException(
                400,
                {
                    "code": assessment.reason_code,
                    "message": "The question is empty, too long, or contains unsupported control characters.",
                },
            )

        question = assessment.normalized_text
        plan = preflight["plan"]
        decision = preflight["decision"]
        if not decision.allowed:
            raise HTTPException(
                422,
                {
                    "status": decision.status,
                    "code": decision.reason_code,
                    "message": decision.user_message,
                },
            )

        self._require_workspace(db, workspace_id, user)
        allowed_ids = self._authorized_indexed_document_ids(db, workspace_id, user)
        if request.document_ids is not None:
            if not set(request.document_ids).issubset(set(allowed_ids)):
                raise HTTPException(
                    400,
                    "One or more selected documents are not indexed or permitted in this workspace",
                )
            allowed_ids = list(dict.fromkeys(request.document_ids))

        conversation = None
        if persist_conversation and request.conversation_id:
            conversation = db.get(Conversation, request.conversation_id)
            if (
                not conversation
                or conversation.workspace_id != workspace_id
                or conversation.user_id != user.id
            ):
                raise HTTPException(404, "Conversation not found")

        effective_mode = plan.retrieval_strategy.value

        def retrieve_for_agent(channel: str, top_k: int) -> dict:
            """Retrieve and ACL-validate evidence before returning it to graph state."""
            raw_evidence = []
            details = {}
            raw_claims = []
            if channel in {"vector", "hybrid"}:
                raw_evidence, details = retrieve(
                    db,
                    workspace_id,
                    question,
                    top_k,
                    mode="vector" if channel == "vector" else "hybrid",
                    document_ids=allowed_ids,
                    include_trace=True,
                )
            if channel in {"graph", "hybrid"} and allowed_ids:
                try:
                    raw_claims = graph_search(
                        workspace_id,
                        query_entities(question),
                        document_ids=allowed_ids,
                        depth=plan.graph_depth,
                    )
                except Exception:
                    # Graph is an optional channel; canonical vector evidence remains usable.
                    raw_claims = []

            validated_vector = self._validate_vector_evidence(
                db, raw_evidence, workspace_id, user, allowed_ids
            )
            validated_graph, _ = self._validate_graph_evidence(
                db, raw_claims, workspace_id, user, allowed_ids
            )
            bounded_vector, bounded_graph = bound_evidence_context(
                validated_vector, validated_graph
            )
            return {
                "vector_evidence": bounded_vector,
                "graph_evidence": bounded_graph,
                "retrieval_details": {
                    "vector_candidate_count": len(details.get("vector_candidates", [])),
                    "lexical_candidate_count": len(details.get("lexical_candidates", [])),
                    "rrf_result_count": len(details.get("rrf_results", [])),
                },
            }

        workflow = run_retrieval_workflow(plan, retrieve_for_agent)
        evidence = workflow.get("vector_evidence", [])
        graph_evidence = workflow.get("graph_evidence", [])
        claims = graph_evidence
        retrieval_details = workflow.get("retrieval_details", {})
        evidence_assessment = workflow.get("evidence_assessment") or assess_evidence(
            evidence, graph_evidence
        )

        valid_labels = {f"S{i}" for i in range(1, len(evidence) + 1)}
        valid_labels.update(f"G{i}" for i in range(1, len(graph_evidence) + 1))
        generated_answer = ""
        if evidence_assessment.sufficient:
            try:
                generated_answer = generate_answer(question, evidence, claims)
            except Exception:
                # Do not persist a conversation or expose provider details/secrets on failure.
                db.rollback()
                raise HTTPException(
                    status_code=503,
                    detail={
                        "code": "model_provider_unavailable",
                        "message": "Answer generation is temporarily unavailable. Please retry later.",
                    },
                ) from None
        answer_verification = verify_generated_answer(
            generated_answer, valid_labels, evidence_sufficient=evidence_assessment.sufficient
        )
        answer = answer_verification.answer
        citations = [
            Citation(
                citation_type="vector",
                citation_label=f"S{i}",
                document_id=item["document_id"],
                filename=item["filename"],
                page_number=item["page_number"],
                chunk_id=item["chunk_id"],
                quote=item["text"][:500],
            )
            for i, item in enumerate(evidence, 1)
        ]
        citations.extend(
            Citation(
                citation_type="graph",
                citation_label=f"G{i}",
                document_id=item["document_id"],
                filename=item["filename"],
                page_number=item["page_number"],
                chunk_id=item["chunk_id"],
                quote=f'{item["subject"]} —{item["predicate"]}→ {item["object"]}',
            )
            for i, item in enumerate(graph_evidence, 1)
        )

        conversation_id = None
        message_id = None
        if persist_conversation:
            if conversation is None:
                conversation = Conversation(
                    workspace_id=workspace_id,
                    user_id=user.id,
                    title=question[:100],
                )
                db.add(conversation)
                db.flush()
            db.add(Message(conversation_id=conversation.id, role="user", content=question))
            source_document_ids = sorted({citation.document_id for citation in citations})
            assistant_message = Message(
                conversation_id=conversation.id,
                role="assistant",
                content=answer,
                source_document_ids_json=json.dumps(source_document_ids),
            )
            db.add(assistant_message)
            db.flush()
            conversation_id = conversation.id
            message_id = assistant_message.id

        audit_id = conversation_id or str(uuid.uuid4())
        db.add(
            AuditEvent(
                workspace_id=workspace_id,
                user_id=user.id,
                action="chat.answered" if persist_conversation else "knowledge.queried",
                resource_type="conversation" if persist_conversation else "query",
                resource_id=audit_id,
                metadata_json=json.dumps(
                    {
                        "retrieval_mode": effective_mode,
                        "source_count": len(evidence) + len(graph_evidence),
                        "evidence_reason": evidence_assessment.reason_code,
                        "answer_verification": answer_verification.reason_code,
                    }
                ),
            )
        )
        db.commit()

        context_chars = sum(len(item["text"]) for item in evidence) + sum(
            len(str(item)) for item in graph_evidence
        )
        trace = {
            "mode": effective_mode,
            "workspace_id": workspace_id,
            "document_filter": allowed_ids,
            "graph_depth": plan.graph_depth,
            # Traces expose aggregate diagnostics only, never user questions or source text.
            "vector_candidate_count": retrieval_details.get("vector_candidate_count", 0),
            "lexical_candidate_count": retrieval_details.get("lexical_candidate_count", 0),
            "rrf_result_count": retrieval_details.get("rrf_result_count", 0),
            "graph_claim_count": len(graph_evidence),
            "final_context_sources": len(evidence) + len(graph_evidence),
            "estimated_context_tokens": context_chars // 4,
            "query_plan": plan.model_dump(mode="json"),
            "policy_reason": decision.reason_code,
            "invalid_citation_labels": answer_verification.invalid_labels,
            "evidence_assessment": evidence_assessment.model_dump(mode="json"),
            "answer_verification": {
                "reason_code": answer_verification.reason_code,
                "referenced_labels": answer_verification.referenced_labels,
                "evidence_quality": answer_verification.evidence_quality,
            },
            "execution_steps": [
                "input_guardrail", "query_planner", "policy_gate",
                *[event["node"] for event in workflow.get("execution_events", [])],
                "answer_generation" if evidence_assessment.sufficient else "answer_skipped",
                "verify_output",
            ],
            "orchestration": {
                "engine": "langgraph",
                "graphs": ["query_preflight", "query_retrieval"],
                "retrieval_events": workflow.get("execution_events", []),
                "retry_count": workflow.get("retry_count", 0),
                "final_top_k": workflow.get("top_k", plan.top_k),
            },
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        }
        strategy = (
            [effective_mode]
            if effective_mode == "graph"
            else ["dense"]
            + (["bm25"] if effective_mode == "hybrid" else [])
            + (["graph"] if claims else [])
        )
        return ChatResponse(
            answer=answer,
            strategy=strategy,
            citations=citations,
            evidence_quality=answer_verification.evidence_quality,
            conversation_id=conversation_id,
            message_id=message_id,
            graph_evidence=graph_evidence,
            retrieval_trace=trace,
        )

    def retrieve_evidence(
        self,
        db: Session,
        *,
        workspace_id: str,
        user: User,
        request: ChatRequest,
    ) -> dict:
        """Return authorized canonical evidence without invoking the answer model."""
        preflight = run_preflight(
            request.question,
            requested_mode=request.retrieval_mode,
            requested_top_k=request.top_k,
            requested_graph_depth=request.graph_depth,
        )
        assessment = preflight["assessment"]
        if not assessment.allowed:
            raise HTTPException(400, {"code": assessment.reason_code, "message": "Invalid question."})
        question = assessment.normalized_text
        plan = preflight["plan"]
        decision = preflight["decision"]
        if not decision.allowed:
            raise HTTPException(422, {"code": decision.reason_code, "message": decision.user_message})

        self._require_workspace(db, workspace_id, user)
        allowed_ids = self._authorized_indexed_document_ids(db, workspace_id, user)
        if request.document_ids is not None:
            if not set(request.document_ids).issubset(set(allowed_ids)):
                raise HTTPException(400, "One or more selected documents are not indexed or permitted")
            allowed_ids = list(dict.fromkeys(request.document_ids))

        mode = plan.retrieval_strategy.value

        def retrieve_for_agent(channel: str, top_k: int) -> dict:
            raw_evidence = []
            details = {}
            raw_claims = []
            if channel in {"vector", "hybrid"}:
                raw_evidence, details = retrieve(
                    db, workspace_id, question, top_k,
                    mode="vector" if channel == "vector" else "hybrid",
                    document_ids=allowed_ids, include_trace=True,
                )
            if channel in {"graph", "hybrid"} and allowed_ids:
                try:
                    raw_claims = graph_search(
                        workspace_id, query_entities(question),
                        document_ids=allowed_ids, depth=plan.graph_depth,
                    )
                except Exception:
                    raw_claims = []
            vector_items = self._validate_vector_evidence(
                db, raw_evidence, workspace_id, user, allowed_ids
            )
            graph_items, _ = self._validate_graph_evidence(
                db, raw_claims, workspace_id, user, allowed_ids
            )
            vector_items, graph_items = bound_evidence_context(vector_items, graph_items)
            return {
                "vector_evidence": vector_items,
                "graph_evidence": graph_items,
                "retrieval_details": {
                    "vector_candidate_count": len(details.get("vector_candidates", [])),
                    "lexical_candidate_count": len(details.get("lexical_candidates", [])),
                },
            }

        workflow = run_retrieval_workflow(plan, retrieve_for_agent)
        evidence = workflow.get("vector_evidence", [])
        graph_evidence = workflow.get("graph_evidence", [])
        details = workflow.get("retrieval_details", {})
        evidence_assessment = workflow.get("evidence_assessment") or assess_evidence(
            evidence, graph_evidence
        )

        db.add(AuditEvent(
            workspace_id=workspace_id, user_id=user.id,
            action="mcp.evidence_retrieved", resource_type="query",
            resource_id=str(uuid.uuid4()),
            metadata_json=json.dumps({
                "retrieval_mode": mode,
                "source_count": len(evidence) + len(graph_evidence),
            }),
        ))
        db.commit()
        return {
            "retrieval_mode": mode,
            "evidence": [{**item, "text": item["text"][:2000]} for item in evidence[:12]],
            "graph_evidence": graph_evidence[:12],
            "trace": {
                "top_k": workflow.get("top_k", plan.top_k),
                "graph_depth": plan.graph_depth,
                "retry_count": workflow.get("retry_count", 0),
                "vector_candidate_count": details.get("vector_candidate_count", 0),
                "lexical_candidate_count": details.get("lexical_candidate_count", 0),
                "authorized_document_count": len(allowed_ids),
                "execution_events": workflow.get("execution_events", []),
                "evidence_quality": evidence_assessment.reason_code,
            },
        }

    def get_document_metadata(
        self, db: Session, *, user: User, workspace_id: str, document_id: str
    ) -> dict:
        self._require_workspace(db, workspace_id, user)
        document = db.get(Document, document_id)
        if not document or document.workspace_id != workspace_id:
            raise HTTPException(404, "Document not found")
        require_document_access(db, document, user, "read")
        db.add(AuditEvent(
            workspace_id=document.workspace_id, user_id=user.id,
            action="mcp.document_metadata_read", resource_type="document",
            resource_id=document.id, metadata_json="{}",
        ))
        db.commit()
        return {
            "document_id": document.id,
            "filename": document.filename,
            "status": document.status,
            "access_mode": document.access_mode,
            "active_generation_id": document.active_generation_id,
            "page_count": document.page_count,
            "chunk_count": document.chunk_count,
            "token_count": document.token_count,
            "entity_count": document.entity_count,
            "relation_count": document.relation_count,
            "file_size": document.file_size,
            "created_at": document.created_at.isoformat() if document.created_at else None,
        }

    def get_document_excerpt(
        self, db: Session, *, user: User, workspace_id: str, document_id: str,
        page_number: int | None = None, max_chars: int = 3000,
    ) -> dict:
        # Reject bool explicitly: bool is an int subclass and otherwise passes
        # numeric range checks (True == 1).
        if type(max_chars) is not int or not 1 <= max_chars <= 5000:
            raise HTTPException(400, "max_chars must be an integer between 1 and 5000")
        if page_number is not None and (
            type(page_number) is not int or page_number < 1
        ):
            raise HTTPException(400, "page_number must be a positive integer")
        self._require_workspace(db, workspace_id, user)
        document = db.get(Document, document_id)
        if not document or document.workspace_id != workspace_id:
            raise HTTPException(404, "Document not found")
        require_document_access(db, document, user, "read")
        if document.status != "indexed":
            raise HTTPException(409, "Document is not indexed")
        statement = select(Chunk).where(
            Chunk.document_id == document.id,
            Chunk.workspace_id == document.workspace_id,
            (Chunk.generation_id == document.active_generation_id)
            if document.active_generation_id else Chunk.generation_id.is_(None),
        )
        if page_number is not None:
            statement = statement.where(Chunk.page_number == page_number)
        chunks = db.scalars(statement.order_by(Chunk.page_number, Chunk.id)).all()
        if not chunks:
            raise HTTPException(404, "No indexed excerpt found for this document/page")
        excerpts = []
        remaining = max_chars
        for chunk in chunks:
            if remaining <= 0:
                break
            excerpt = chunk.text[:remaining]
            excerpts.append({
                "chunk_id": chunk.id,
                "page_number": chunk.page_number,
                "text": excerpt,
            })
            remaining -= len(excerpt)
        db.add(AuditEvent(
            workspace_id=document.workspace_id, user_id=user.id,
            action="mcp.document_excerpt_read", resource_type="document",
            resource_id=document.id,
            metadata_json=json.dumps({"page_number": page_number, "max_chars": max_chars}),
        ))
        db.commit()
        return {
            "document_id": document.id,
            "filename": document.filename,
            "excerpts": excerpts,
            "truncated": sum(len(chunk.text) for chunk in chunks) > max_chars,
        }

    @staticmethod
    def _require_workspace(db: Session, workspace_id: str, user: User) -> Workspace:
        membership = db.scalar(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.user_id == user.id,
            )
        )
        if not membership:
            raise HTTPException(404, "Workspace not found")
        workspace = db.get(Workspace, workspace_id)
        if not workspace:
            raise HTTPException(404, "Workspace not found")
        return workspace

    @staticmethod
    def _authorized_indexed_document_ids(
        db: Session, workspace_id: str, user: User
    ) -> list[str]:
        documents = db.scalars(
            select(Document).where(
                Document.workspace_id == workspace_id,
                Document.status == "indexed",
            )
        ).all()
        allowed = []
        for document in documents:
            try:
                require_document_access(db, document, user, "read")
            except HTTPException:
                continue
            allowed.append(document.id)
        return allowed

    @staticmethod
    def _validate_vector_evidence(
        db: Session,
        candidates: list[dict],
        workspace_id: str,
        user: User,
        allowed_ids: list[str],
    ) -> list[dict]:
        """Rebuild evidence from canonical SQL rows, never from vector payload text."""
        validated = []
        seen = set()
        for candidate in candidates:
            chunk_id = candidate.get("chunk_id")
            chunk = db.get(Chunk, chunk_id) if chunk_id else None
            if not chunk or chunk.id in seen or chunk.document_id not in allowed_ids:
                continue
            document = db.get(Document, chunk.document_id)
            if (
                not document
                or document.workspace_id != workspace_id
                or document.status != "indexed"
                or (chunk.generation_id != document.active_generation_id if document.active_generation_id else chunk.generation_id is not None)
            ):
                continue
            try:
                require_document_access(db, document, user, "read")
            except HTTPException:
                continue
            seen.add(chunk.id)
            validated.append(
                {
                    "chunk_id": chunk.id,
                    "document_id": document.id,
                    "filename": document.filename,
                    "page_number": chunk.page_number,
                    "text": chunk.text,
                    "score": candidate.get("score"),
                }
            )
        return validated

    @staticmethod
    def _validate_graph_evidence(
        db: Session,
        candidates: list[dict],
        workspace_id: str,
        user: User,
        allowed_ids: list[str],
    ) -> tuple[list[dict], list[dict]]:
        validated = []
        claims = []
        seen = set()
        for candidate in candidates:
            document_id = candidate.get("document_id")
            chunk_id = candidate.get("chunk_id")
            if not document_id or document_id not in allowed_ids or not chunk_id:
                continue
            document = db.get(Document, document_id)
            chunk = db.get(Chunk, chunk_id)
            if (
                not document
                or not chunk
                or chunk.document_id != document.id
                or document.workspace_id != workspace_id
                or document.status != "indexed"
                or (chunk.generation_id != document.active_generation_id if document.active_generation_id else chunk.generation_id is not None)
            ):
                continue
            try:
                require_document_access(db, document, user, "read")
            except HTTPException:
                continue
            key = (document.id, chunk.id, candidate.get("subject"), candidate.get("predicate"), candidate.get("object"))
            if key in seen:
                continue
            seen.add(key)
            item = {
                "subject": candidate.get("subject"),
                "predicate": candidate.get("predicate"),
                "object": candidate.get("object"),
                "document_id": document.id,
                "filename": document.filename,
                "page_number": chunk.page_number,
                "chunk_id": chunk.id,
                "path_entities": candidate.get("path_entities", []),
                "hop_count": candidate.get("hop_count", 1),
                "source_excerpt": chunk.text[:2000],
            }
            validated.append(item)
            claims.append(item)
        return validated, claims


query_service = QueryService()
