from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshRequest(BaseModel):
    refresh_token: str


class MeResponse(BaseModel):
    id: UUID
    email: str
    role: str
    org_id: UUID


class CreateTicketRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=500)
    body: str = Field(min_length=1)


class UpdateTicketRequest(BaseModel):
    status: str
    version: int = Field(ge=1)


class CreateCommentRequest(BaseModel):
    body: str = Field(min_length=1)


class TriageInfo(BaseModel):
    status: str
    category: str | None = None
    priority: str | None = None
    sentiment: str | None = None
    confidence: float | None = None


class TicketResponse(BaseModel):
    id: str
    org_id: str
    customer_id: str
    assignee_id: str | None
    subject: str
    body: str
    status: str
    priority: str
    version: int
    sla_due_at: str
    sla_breached_at: str | None = None
    triage: TriageInfo
    created_at: str
    updated_at: str


class TicketListResponse(BaseModel):
    items: list[TicketResponse]
    next_cursor: str | None


class CommentResponse(BaseModel):
    id: UUID
    ticket_id: UUID
    author_id: UUID
    body: str
    created_at: datetime


class CommentListResponse(BaseModel):
    items: list[CommentResponse]


class HistoryItemResponse(BaseModel):
    type: str
    payload: dict[str, Any]
    created_at: datetime


class TicketHistoryResponse(BaseModel):
    items: list[HistoryItemResponse]


class CreateKBArticleRequest(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    content: str = Field(min_length=1)


class CreateKBArticleResponse(BaseModel):
    id: UUID
    status: str


class KBArticleResponse(BaseModel):
    id: UUID
    title: str
    status: str
    chunk_count: int


class KBSearchItem(BaseModel):
    article_id: str
    chunk_id: str
    score: float
    snippet: str


class KBSearchResponse(BaseModel):
    items: list[KBSearchItem]


class CitationItem(BaseModel):
    article_id: str
    chunk_id: str


class SuggestedReplyResponse(BaseModel):
    reply: str
    citations: list[CitationItem]
    model: str
    latency_ms: int
