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
