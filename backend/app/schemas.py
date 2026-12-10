from pydantic import BaseModel, EmailStr, Field
from typing import Literal

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"

class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)

class WorkspaceResponse(BaseModel):
    id: str
    name: str

class ChatRequest(BaseModel):
    question: str = Field(min_length=3, max_length=8000)
    top_k: int = Field(default=6, ge=1, le=20)
    conversation_id: str | None = None
    retrieval_mode: Literal["vector", "graph", "hybrid"] = "hybrid"
    document_ids: list[str] | None = None
    graph_depth: int = Field(default=2, ge=1, le=3)

class Citation(BaseModel):
    citation_type: Literal["vector", "graph"] = "vector"
    citation_label: str = ""
    document_id: str
    filename: str
    page_number: int
    chunk_id: str
    quote: str

class ChatResponse(BaseModel):
    answer: str
    strategy: list[str]
    citations: list[Citation]
    evidence_quality: Literal["supported", "partially_supported", "insufficient_evidence"]
    conversation_id: str | None = None
    message_id: str | None = None
    graph_evidence: list[dict] = Field(default_factory=list)
    retrieval_trace: dict = Field(default_factory=dict)

class DatasetCreate(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    description: str = Field(default="", max_length=4000)

class GoldenCaseCreate(BaseModel):
    question: str = Field(min_length=3, max_length=8000)
    reference_answer: str = Field(default="", max_length=12000)
    reference_chunk_ids: list[str] = Field(default_factory=list)
    required_entities: list[str] = Field(default_factory=list)
    required_relations: list[str] = Field(default_factory=list)
    answerable: bool = True
    category: str = "direct"
    difficulty: Literal["easy", "medium", "hard"] = "medium"

class EvaluationCreate(BaseModel):
    dataset_id: str
    top_k: int = Field(default=6, ge=1, le=20)
    dataset_version: int | None = Field(default=None, ge=1)
    document_ids: list[str] = Field(default_factory=list)

class FeedbackCreate(BaseModel):
    workspace_id: str
    message_id: str | None = None
    rating: Literal["helpful", "not_helpful"]
    reason: str = Field(default="", max_length=2000)

class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=255)

class DocumentPermissionCreate(BaseModel):
    user_id: str
    permission: Literal["read", "write", "admin"] = "read"
