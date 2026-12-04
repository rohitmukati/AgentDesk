from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    PrivateAttr,
    field_validator,
    model_validator,
)

from app.core.attachments import (
    MAX_ATTACHMENTS,
    MAX_B64_CHARS,
    AttachmentError,
    PreparedAttachment,
    check_total,
    prepare_attachment,
)

MAX_QUERY_LENGTH = 20_000

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserResponse(BaseModel):
    id: UUID
    email: EmailStr


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserResponse


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

class AttachmentIn(BaseModel):
    """A file or image sent with a chat message. The bytes travel as base64 inside the JSON body."""

    name: str = Field(min_length=1, max_length=255, description="File name (shown to the model; reduced to harmless characters).")
    mime_type: str = Field(default="", max_length=100, description="image/png, image/jpeg, image/webp, application/pdf or a text type.")
    data: str = Field(min_length=1, max_length=MAX_B64_CHARS, description="The file content, base64 encoded.")
    _prepared: PreparedAttachment | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def validate_content(self):
        try:
            self._prepared = prepare_attachment(self.name, self.mime_type, self.data)
        except AttachmentError as exc:
            raise ValueError(str(exc)) from exc
        return self

    @property
    def prepared(self) -> PreparedAttachment:
        assert self._prepared is not None
        return self._prepared


class AttachmentInfo(BaseModel):
    """What is kept and shown about an attachment afterwards: never its content."""

    name: str
    mime_type: str
    size: int


class AgentRequest(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
        json_schema_extra={
            "examples": [
                {"query": "Hi! What can you help me with?"},
                {
                    "query": (
                        "Research the official LangGraph docs. Explain StateGraph "
                        "in beginner-friendly language and include source URLs."
                    )
                },
            ]
        },
    )

    conversation_id: UUID | None = Field(default=None, description="Existing conversation to continue. Omit to start a new conversation.")

    query: str = Field(
        min_length=1,
        max_length=MAX_QUERY_LENGTH,
        description="The user's message. The main agent chooses chat or research.",
    )
    research_mode: Literal["chat", "deep"] = Field(
        default="chat",
        description=(
            "\"deep\" runs the Deep Research pipeline: a lead agent plans, parallel researchers gather evidence, then a writer, "
            "claim verifier and reviewer produce the report (slower, uses more tokens). In the chat window this is Deep research in "
            "the + menu: on = every message runs the pipeline; off (\"chat\") = the chat assistant (web search and your connectors). "
            "Whenever research does run, it is always the Deep Agent pipeline. The old value \"standard\" is still accepted and means \"chat\"."
        ),
    )
    think: bool = Field(
        default=False,
        description="Chat answers use more reasoning effort (slower, more tokens). Deep research automatically enables extended thinking.",
    )
    attachments: list[AttachmentIn] = Field(
        default_factory=list,
        max_length=MAX_ATTACHMENTS,
        description=(
            "Images (PNG, JPEG, WebP), PDFs and text files for this message. Chat only: Deep research does not take attachments."
        ),
    )

    @field_validator("research_mode", mode="before")
    @classmethod
    def accept_legacy_standard(cls, value):
        # "standard" used to name the non-deep path; there is no standard research workflow any more.
        return "chat" if value == "standard" else value

    @model_validator(mode="after")
    def deep_research_enables_thinking(self):
        if self.research_mode == "deep":
            self.think = True
        return self

    @model_validator(mode="after")
    def check_attachments(self):
        if not self.attachments:
            return self
        if self.research_mode == "deep":
            raise ValueError("Attachments are not supported with Deep research. Turn Deep research off to attach files.")
        try:
            check_total([item.prepared for item in self.attachments])
        except AttachmentError as exc:
            raise ValueError(str(exc)) from exc
        return self

    def prepared_attachments(self) -> list[PreparedAttachment]:
        """The validated attachments in the form the agent uses."""
        return [item.prepared for item in self.attachments]

    @field_validator("query")
    @classmethod
    def reject_prompt_injection(cls, value: str) -> str:
        from app.agents.injection_check import find_injection

        if find_injection(value):
            raise ValueError("Your message looks like an attempt to override the assistant's instructions.")
        return value
    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must contain at least one non-whitespace character")
        return value


class SourceItem(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    url: str = Field(min_length=1, max_length=4096)
    snippet: str = Field(default="", max_length=1200)
    # Optional to keep existing conversations and stored source records backward-compatible.
    quality_score: int | None = Field(default=None, ge=0, le=100)
    quality_tier: int | None = Field(default=None, ge=1, le=4)
    quality_label: str | None = Field(default=None, max_length=80)
    quality_reason: str | None = Field(default=None, max_length=500)

    @field_validator("url")
    @classmethod
    def url_must_be_http(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("source URL must use HTTP or HTTPS")
        return value


class UsageCallDetail(BaseModel):
    sequence: int = 0
    step: str = "agent"
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    reasoning_tokens_source: Literal["provider", "derived_from_total", "missing"] = "missing"
    total_tokens: int | None = None
    duration_ms: int = 0
    fallback: bool = False
    status: Literal["success", "error"] = "success"
    # Estimated list-price cost of this call in USD; None when the model is unpriced or usage is unknown.
    cost_usd: float | None = None


class PromptUsageReport(BaseModel):
    recorded: bool = True
    calls: list[UsageCallDetail] = Field(default_factory=list)
    total_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    reasoning_tokens: int | None = None
    # Optional on purpose: older persisted reports predate per-metric completeness.
    total_tokens_complete: bool | None = None
    total_tokens_reported_calls: int | None = None
    total_tokens_known_calls: int | None = None
    input_tokens_complete: bool | None = None
    output_tokens_complete: bool | None = None
    input_tokens_reported_calls: int | None = None
    output_tokens_reported_calls: int | None = None
    reasoning_tokens_reported_calls: int | None = None
    reasoning_tokens_derived_calls: int | None = None
    tokens_complete: bool = True
    reasoning_tokens_complete: bool = True
    search_count: int = 0
    rewrite_attempts: int = 0
    fallback_used: bool = False
    total_elapsed_ms: int = 0
    llm_elapsed_ms: int | None = None
    # Estimated list-price cost (see app/llm/pricing.py). Optional: reports saved before this feature have none.
    cost_usd: float | None = None
    cost_complete: bool | None = None
    cost_unpriced_models: list[str] = Field(default_factory=list)


class ChatUsageSummary(BaseModel):
    prompt_count: int = 0
    total_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    reasoning_tokens: int | None = None
    total_tokens_complete: bool = True
    total_tokens_reported_calls: int = 0
    total_tokens_known_calls: int = 0
    input_tokens_complete: bool = True
    output_tokens_complete: bool = True
    input_tokens_reported_calls: int = 0
    output_tokens_reported_calls: int = 0
    reasoning_tokens_reported_calls: int = 0
    reasoning_tokens_derived_calls: int = 0
    tokens_complete: bool = True
    reasoning_tokens_complete: bool = True
    search_count: int = 0
    rewrite_attempts: int = 0
    fallback_used: bool = False
    total_elapsed_ms: int = 0
    llm_elapsed_ms: int = 0
    cost_usd: float | None = None
    cost_complete: bool = True
    cost_unpriced_models: list[str] = Field(default_factory=list)


class ToolCallRecord(BaseModel):
    """One tool card (a web search or a connector call) saved with an assistant answer."""

    call_id: str
    tool_name: str = "tool"
    tool: str = ""
    arguments: str = ""
    preview: str = ""
    state: Literal["done", "failed", "denied"] = "done"
    seconds: float = 0.0


class AgentResponse(BaseModel):
    request_id: UUID
    conversation_id: UUID
    status: Literal["completed"] = "completed"
    query: str
    route: Literal["chat", "research"] | None = None
    final_response: str
    sources: list[SourceItem] = Field(default_factory=list)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    research_attempts: int = 0
    review_approved: bool | None = None
    review_summary: str | None = None
    requested_exports: list[Literal["pdf", "docx", "pptx", "csv", "md"]] = Field(default_factory=list)
    export_title: str | None = None
    export_markdown: str | None = None
    elapsed_ms: int
    engine_used: str | None = None
    usage: PromptUsageReport | None = None
    attachments: list[AttachmentInfo] = Field(default_factory=list)


class ConversationListItem(BaseModel):
    conversation_id: UUID
    title: str
    created_at: str
    updated_at: str
    message_count: int
    usage_summary: ChatUsageSummary | None = None


class EditConversationMessageRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=MAX_QUERY_LENGTH)

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Message content must not be blank")
        return value


class CanvasReportUpdateRequest(BaseModel):
    """An edited assistant report; use the export-sized limit, not the chat prompt limit."""

    model_config = ConfigDict(str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=200_000)

    @field_validator("content")
    @classmethod
    def content_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Report content must not be blank")
        return value


class ConversationMessage(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    # Identifies the run behind an assistant answer (also its LangSmith trace id); needed to rate it.
    request_id: UUID | None = None
    content: str
    sources: list[SourceItem] = Field(default_factory=list)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    route: Literal["chat", "research"] | None = None
    export_markdown: str | None = None
    export_title: str | None = None
    created_at: str
    usage: PromptUsageReport | None = None
    attachments: list[AttachmentInfo] = Field(default_factory=list)


class FeedbackRequest(BaseModel):
    """A thumbs-up/down on one assistant answer."""

    conversation_id: UUID
    request_id: UUID
    vote: Literal["up", "down"]
    comment: str | None = Field(default=None, max_length=500)


class FeedbackResponse(BaseModel):
    recorded: bool = Field(description="False when tracing is not enabled or LangSmith could not be reached.")


class ConversationHistoryResponse(BaseModel):
    conversation_id: UUID
    title: str
    messages: list[ConversationMessage]
    has_older_messages: bool = False
    usage_summary: ChatUsageSummary | None = None


class CreateConversationResponse(ConversationListItem):
    pass


class SaveApiKeyRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    api_key: str = Field(min_length=8, max_length=512, repr=False)

    @field_validator("api_key")
    @classmethod
    def no_whitespace_inside(cls, value: str) -> str:
        if any(character.isspace() for character in value):
            raise ValueError("API key must not contain spaces or line breaks")
        return value


class ApiKeyStatus(BaseModel):
    provider: Literal["google", "groq", "tavily"]
    label: str
    required: bool
    configured: bool
    hint: str | None = None
    updated_at: str | None = None


class ApiKeysResponse(BaseModel):
    server_fallback_enabled: bool
    providers: list[ApiKeyStatus]


class ExportRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    format: Literal["pdf", "docx", "pptx", "csv", "md"]
    title: str = Field(default="Research report", max_length=300)
    markdown: str = Field(min_length=1, max_length=200_000)
    sources: list[SourceItem] = Field(default_factory=list, max_length=100)
    conversation_id: UUID | None = Field(default=None, description="When set, the file is also listed under that chat's files.")


class ChatFile(BaseModel):
    id: UUID
    format: Literal["pdf", "docx", "pptx", "csv", "md"]
    title: str
    filename: str
    created_at: str


class ConnectorToolOut(BaseModel):
    name: str
    description: str = ""
    read_only: bool = False
    enabled: bool = False


class ConnectorOut(BaseModel):
    id: str
    name: str
    server_url: str
    auth_type: Literal["none", "bearer", "oauth"]
    token_hint: str | None = None
    needs_reauth: bool = False
    connected: bool = True
    enabled: bool = True
    last_tested_at: str | None = None
    last_error: str | None = None
    tools: list[ConnectorToolOut] = Field(default_factory=list)


class ConnectorsResponse(BaseModel):
    connectors: list[ConnectorOut]


class CreateConnectorRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=60)
    server_url: str = Field(min_length=8, max_length=500)
    token: str | None = Field(default=None, max_length=2048, repr=False)
    auth_type: Literal["none", "bearer", "oauth"] | None = None
    oauth_client_id: str | None = Field(default=None, max_length=300)
    oauth_client_secret: str | None = Field(default=None, max_length=1000, repr=False)


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["allow", "always", "deny"]


class OAuthStartResponse(BaseModel):
    authorization_url: str


class UpdateConnectorRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    enabled: bool | None = None
    tool_overrides: dict[str, bool] | None = None
    token: str | None = Field(default=None, max_length=2048, repr=False)


class MemoryItem(BaseModel):
    id: str
    content: str
    created_at: str | None = None


class MemoriesResponse(BaseModel):
    enabled: bool = True
    limit: int = 30
    memories: list[MemoryItem] = Field(default_factory=list)


class AddMemoryRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    content: str = Field(min_length=3, max_length=240)
