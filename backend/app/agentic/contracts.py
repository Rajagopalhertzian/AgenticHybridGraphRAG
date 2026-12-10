from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field

class QueryIntent(StrEnum):
    DOCUMENT_QA = "document_qa"
    SUMMARIZE = "summarize"
    COMPARE = "compare"
    EXPLAIN_RELATIONSHIP = "explain_relationship"
    TOOL_REQUEST = "tool_request"
    UNSUPPORTED = "unsupported"

class RetrievalStrategy(StrEnum):
    NONE = "none"
    DENSE = "vector"
    HYBRID = "hybrid"
    GRAPH = "graph"

class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

class QueryPlan(BaseModel):
    model_config = ConfigDict(frozen=True)
    intent: QueryIntent
    retrieval_strategy: RetrievalStrategy
    risk_level: RiskLevel = RiskLevel.LOW
    needs_retrieval: bool = True
    needs_tool: bool = False
    top_k: int = Field(ge=1, le=12)
    graph_depth: int = Field(ge=1, le=2)
    reason_code: str
    confidence: float = Field(ge=0.0, le=1.0)
