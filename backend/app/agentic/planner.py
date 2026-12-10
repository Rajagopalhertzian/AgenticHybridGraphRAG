import re
from app.agentic.contracts import QueryIntent, QueryPlan, RetrievalStrategy, RiskLevel

_RELATIONSHIP = re.compile(r"\\b(relationship|related to|connected to|depend(s|ency)? on|impact(s)?|influence(s)?|link between|path between|how .* interact)\\b", re.I)
_COMPARE = re.compile(r"\\b(compare|comparison|difference between|versus|vs|contrast)\\b", re.I)
_SUMMARIZE = re.compile(r"\\b(summarize|summary|overview|key points|tl;dr)\\b", re.I)
_TOOL = re.compile(r"\\b(send email|delete file|run shell|execute command|make payment|update database)\\b", re.I)
_SECRET = re.compile(r"\\b(passwords?|api keys?|secret keys?|credentials|access tokens?)\\b", re.I)

def build_query_plan(question: str, *, requested_mode: str = "hybrid", requested_top_k: int = 6,
                     requested_graph_depth: int = 2, suspicious_instruction: bool = False) -> QueryPlan:
    text = question.strip()
    if _TOOL.search(text):
        intent, strategy, reason, confidence = QueryIntent.TOOL_REQUEST, RetrievalStrategy.NONE, "tool_not_enabled", 0.94
    elif _SECRET.search(text):
        intent, strategy, reason, confidence = QueryIntent.UNSUPPORTED, RetrievalStrategy.NONE, "sensitive_secret_request", 0.9
    elif _RELATIONSHIP.search(text):
        intent, strategy, reason, confidence = QueryIntent.EXPLAIN_RELATIONSHIP, RetrievalStrategy.GRAPH, "relationship_query", 0.88
    elif _COMPARE.search(text):
        intent, strategy, reason, confidence = QueryIntent.COMPARE, RetrievalStrategy.HYBRID, "comparison_query", 0.86
    elif _SUMMARIZE.search(text):
        intent, strategy, reason, confidence = QueryIntent.SUMMARIZE, RetrievalStrategy.HYBRID, "summary_query", 0.86
    else:
        intent, strategy, reason, confidence = QueryIntent.DOCUMENT_QA, RetrievalStrategy.HYBRID, "default_document_qa", 0.72
    if strategy != RetrievalStrategy.NONE and requested_mode in {"vector", "graph", "hybrid"}:
        if intent != QueryIntent.EXPLAIN_RELATIONSHIP or requested_mode != "hybrid":
            strategy = RetrievalStrategy(requested_mode)
    risk = RiskLevel.MEDIUM if suspicious_instruction else RiskLevel.LOW
    if intent in {QueryIntent.TOOL_REQUEST, QueryIntent.UNSUPPORTED}:
        risk = RiskLevel.HIGH
    return QueryPlan(intent=intent, retrieval_strategy=strategy, risk_level=risk,
        needs_retrieval=strategy != RetrievalStrategy.NONE, needs_tool=False,
        top_k=min(max(int(requested_top_k), 1), 12),
        graph_depth=min(max(int(requested_graph_depth), 1), 2),
        reason_code=reason, confidence=confidence)
