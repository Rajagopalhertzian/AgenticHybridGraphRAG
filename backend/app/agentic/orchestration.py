from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agentic.input_policy import InputAssessment, assess_user_input
from app.agentic.planner import build_query_plan
from app.agentic.policy import PolicyDecision, authorize_plan
from app.agentic.contracts import QueryPlan


class QueryPreflightState(TypedDict, total=False):
    question: str
    requested_mode: str
    requested_top_k: int
    requested_graph_depth: int
    assessment: InputAssessment
    plan: QueryPlan
    decision: PolicyDecision


def _input_guardrail(state: QueryPreflightState) -> dict[str, Any]:
    return {"assessment": assess_user_input(state.get("question", ""))}


def _route_after_guardrail(state: QueryPreflightState) -> str:
    assessment = state["assessment"]
    return "plan" if assessment.allowed else "stop"


def _query_planner(state: QueryPreflightState) -> dict[str, Any]:
    assessment = state["assessment"]
    return {
        "plan": build_query_plan(
            assessment.normalized_text,
            requested_mode=state.get("requested_mode", "hybrid"),
            requested_top_k=state.get("requested_top_k", 6),
            requested_graph_depth=state.get("requested_graph_depth", 2),
            suspicious_instruction=assessment.suspicious_instruction,
        )
    }


def _policy_gate(state: QueryPreflightState) -> dict[str, Any]:
    return {"decision": authorize_plan(state["plan"])}


def _build_preflight_graph():
    graph = StateGraph(QueryPreflightState)
    graph.add_node("input_guardrail", _input_guardrail)
    graph.add_node("query_planner", _query_planner)
    graph.add_node("policy_gate", _policy_gate)
    graph.add_edge(START, "input_guardrail")
    graph.add_conditional_edges(
        "input_guardrail",
        _route_after_guardrail,
        {"plan": "query_planner", "stop": END},
    )
    graph.add_edge("query_planner", "policy_gate")
    graph.add_edge("policy_gate", END)
    return graph.compile()


query_preflight_graph = _build_preflight_graph()


def run_preflight(
    question: str,
    *,
    requested_mode: str = "hybrid",
    requested_top_k: int = 6,
    requested_graph_depth: int = 2,
) -> QueryPreflightState:
    """Run the bounded LangGraph input, planning and policy subgraph.

    The state is request-scoped and is not checkpointed or logged. The canonical
    QueryService remains responsible for workspace/document authorization,
    retrieval, evidence validation, generation and persistence.
    """
    return query_preflight_graph.invoke(
        {
            "question": question,
            "requested_mode": requested_mode,
            "requested_top_k": requested_top_k,
            "requested_graph_depth": requested_graph_depth,
        },
        config={"recursion_limit": 8},
    )

class RetrievalWorkflowState(TypedDict, total=False):
    """Ephemeral, request-scoped state. Never checkpoint or persist evidence here."""
    plan: QueryPlan
    top_k: int
    retry_count: int
    retrieve_fn: Any
    vector_evidence: list[dict]
    graph_evidence: list[dict]
    retrieval_details: dict
    evidence_assessment: Any
    execution_events: list[dict]


def _select_retrieval_node(state: RetrievalWorkflowState) -> str:
    strategy = state["plan"].retrieval_strategy.value
    return {
        "vector": "vector_retrieval",
        "hybrid": "hybrid_retrieval",
        "graph": "graph_retrieval",
        "none": "finish_empty",
    }.get(strategy, "finish_empty")


def _run_retrieval(state: RetrievalWorkflowState, channel: str) -> dict[str, Any]:
    result = state["retrieve_fn"](channel, state["top_k"])
    return {
        "vector_evidence": result.get("vector_evidence", []),
        "graph_evidence": result.get("graph_evidence", []),
        "retrieval_details": result.get("retrieval_details", {}),
        "execution_events": state.get("execution_events", []) + [{
            "node": f"{channel}_retrieval",
            "status": "completed",
            "vector_evidence_count": len(result.get("vector_evidence", [])),
            "graph_evidence_count": len(result.get("graph_evidence", [])),
        }],
    }


def _vector_retrieval(state: RetrievalWorkflowState) -> dict[str, Any]:
    return _run_retrieval(state, "vector")


def _hybrid_retrieval(state: RetrievalWorkflowState) -> dict[str, Any]:
    return _run_retrieval(state, "hybrid")


def _graph_retrieval(state: RetrievalWorkflowState) -> dict[str, Any]:
    return _run_retrieval(state, "graph")


def _assess_retrieval(state: RetrievalWorkflowState) -> dict[str, Any]:
    from app.agentic.output import assess_evidence

    assessment = assess_evidence(
        state.get("vector_evidence", []),
        state.get("graph_evidence", []),
    )
    events = state.get("execution_events", []) + [{
        "node": "evidence_evaluator",
        "status": "completed",
        "evidence_count": assessment.evidence_count,
        "sufficient": assessment.sufficient,
        "reason_code": assessment.reason_code,
    }]
    return {"evidence_assessment": assessment, "execution_events": events}


def _route_after_assessment(state: RetrievalWorkflowState) -> str:
    assessment = state["evidence_assessment"]
    if assessment.sufficient:
        return "complete"
    strategy = state["plan"].retrieval_strategy.value
    if strategy in {"vector", "hybrid"} and state.get("retry_count", 0) < 1 and state.get("top_k", 6) < 12:
        return "retry"
    return "complete"


def _prepare_retry(state: RetrievalWorkflowState) -> dict[str, Any]:
    next_top_k = min(12, max(state.get("top_k", 6) + 2, state.get("top_k", 6) * 2))
    return {
        "top_k": next_top_k,
        "retry_count": state.get("retry_count", 0) + 1,
        "execution_events": state.get("execution_events", []) + [{
            "node": "retrieval_retry",
            "status": "started",
            "reason": "insufficient_evidence",
            "attempt": state.get("retry_count", 0) + 1,
            "top_k": next_top_k,
        }],
    }


def _build_retrieval_graph():
    graph = StateGraph(RetrievalWorkflowState)
    graph.add_node("vector_retrieval", _vector_retrieval)
    graph.add_node("hybrid_retrieval", _hybrid_retrieval)
    graph.add_node("graph_retrieval", _graph_retrieval)
    graph.add_node("assess_evidence", _assess_retrieval)
    graph.add_node("prepare_retry", _prepare_retry)
    graph.add_node("finish_empty", lambda state: {
        "vector_evidence": [], "graph_evidence": [], "retrieval_details": {},
        "evidence_assessment": None,
        "execution_events": state.get("execution_events", []) + [{
            "node": "retrieval", "status": "skipped", "reason": "strategy_none"
        }],
    })
    graph.add_conditional_edges(
        START,
        _select_retrieval_node,
        {
            "vector_retrieval": "vector_retrieval",
            "hybrid_retrieval": "hybrid_retrieval",
            "graph_retrieval": "graph_retrieval",
            "finish_empty": "finish_empty",
        },
    )
    for node in ("vector_retrieval", "hybrid_retrieval", "graph_retrieval"):
        graph.add_edge(node, "assess_evidence")
    graph.add_conditional_edges(
        "assess_evidence",
        _route_after_assessment,
        {"retry": "prepare_retry", "complete": END},
    )
    graph.add_conditional_edges(
        "prepare_retry",
        _select_retrieval_node,
        {
            "vector_retrieval": "vector_retrieval",
            "hybrid_retrieval": "hybrid_retrieval",
            "graph_retrieval": "graph_retrieval",
            "finish_empty": "finish_empty",
        },
    )
    graph.add_edge("finish_empty", END)
    return graph.compile()


query_retrieval_graph = _build_retrieval_graph()


def run_retrieval_workflow(
    plan: QueryPlan,
    retrieve_fn: Any,
) -> RetrievalWorkflowState:
    """Execute one strategy-specific retrieval path and at most one bounded retry.

    retrieve_fn must enforce workspace/document ACLs and return only canonical,
    validated evidence. It is supplied by QueryService and is never client-controlled.
    """
    return query_retrieval_graph.invoke(
        {
            "plan": plan,
            "top_k": plan.top_k,
            "retry_count": 0,
            "retrieve_fn": retrieve_fn,
            "execution_events": [],
        },
        config={"recursion_limit": 12},
    )
