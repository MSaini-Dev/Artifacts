"""Pydantic request schemas shared by the API routes."""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ProviderCreate(BaseModel):
    name: str
    base_url: str
    status: str = "active"
    rate_limit: Optional[str] = None


class ProviderUpdate(BaseModel):
    name: Optional[str] = None
    base_url: Optional[str] = None
    status: Optional[str] = None
    rate_limit: Optional[str] = None


class ModelCreate(BaseModel):
    provider_id: int
    name: str
    status: str = "active"
    preference: Optional[str] = None
    model_size: Optional[float] = 100.0
    context_window: Optional[int] = None
    RPM: Optional[int] = None
    RPD: Optional[int] = None
    TPM: Optional[int] = None
    TPD: Optional[int] = None
    disabled_reason: Optional[str] = None
    rate_limit: Optional[str] = None


class ModelUpdate(BaseModel):
    provider_id: Optional[int] = None
    name: Optional[str] = None
    status: Optional[str] = None
    preference: Optional[str] = None
    model_size: Optional[float] = None
    context_window: Optional[int] = None
    RPM: Optional[int] = None
    RPD: Optional[int] = None
    TPM: Optional[int] = None
    TPD: Optional[int] = None
    disabled_reason: Optional[str] = None
    rate_limit: Optional[str] = None


class APIKeyCreate(BaseModel):
    provider_id: int
    unique_name: str
    env_key: str
    status: str = "active"
    rate_limit: Optional[str] = None
    disabled_reason: Optional[str] = None


class APIKeyUpdate(BaseModel):
    provider_id: Optional[int] = None
    unique_name: Optional[str] = None
    env_key: Optional[str] = None
    status: Optional[str] = None
    rate_limit: Optional[str] = None
    disabled_reason: Optional[str] = None


class ToolExecuteRequest(BaseModel):
    tool_name: str
    arguments: Dict[str, Any] = {}


class ToolCreateRequest(BaseModel):
    file_name: str
    content: str
    mode: str = "x"


class ToolSourceRequest(BaseModel):
    content: str = Field(max_length=262144)


class ToolAgentAssignmentRequest(BaseModel):
    agent_ids: List[str] = Field(default_factory=list, max_length=100)


class ToolEnabledRequest(BaseModel):
    enabled: bool


class AgentProfileRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=2000)
    system_prompt: str = Field(min_length=1, max_length=50000)
    tool_names: List[str] = Field(default_factory=list, max_length=200)
    profile_photo: Optional[str] = None


class ConversationCreate(BaseModel):
    title: Optional[str] = "New Chat"


class ConversationUpdate(BaseModel):
    title: str


class ChatRequest(BaseModel):
    message: str
    mode: str = "agent"  # "agent" or "direct"
    agent_id: Optional[str] = None
    temperature: float = 0.2
    max_turns: int = Field(default=20, ge=1, le=50)
    conversation_id: Optional[int] = None


class PlaygroundMessage(BaseModel):
    role: str
    content: str = Field(max_length=4000)


class PlaygroundTurnRequest(BaseModel):
    audio_base64: str = Field(min_length=1, max_length=15_000_000)
    mime_type: str = Field(min_length=1, max_length=64)
    history: List[PlaygroundMessage] = Field(default_factory=list, max_length=12)
    voice: str = Field(default="af_sarah", min_length=1, max_length=64)
    speed: float = Field(default=1, ge=0.5, le=2)
    language_codes: List[str] = Field(default_factory=list, max_length=10)


class PlaygroundTranscriptionRequest(BaseModel):
    audio_base64: str = Field(min_length=1, max_length=15_000_000)
    mime_type: str = Field(min_length=1, max_length=64)
    language_codes: List[str] = Field(default_factory=list, max_length=10)


class MeshMessageRequest(BaseModel):
    dest: str = Field(min_length=1, max_length=128)
    msg: str = Field(min_length=1, max_length=10000)


class MeshConnectRequest(BaseModel):
    url: str = Field(min_length=1, max_length=512)


class MeshNameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=32)


class MeshAgentRequest(BaseModel):
    peer_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=100000)
    temperature: float = Field(default=0.2, ge=0, le=1)
    max_turns: int = Field(default=20, ge=1, le=50)
    conversation_id: Optional[int] = None

__all__ = [
    "ProviderCreate",
    "ProviderUpdate",
    "ModelCreate",
    "ModelUpdate",
    "APIKeyCreate",
    "APIKeyUpdate",
    "ToolExecuteRequest",
    "ToolCreateRequest",
    "ToolSourceRequest",
    "ToolAgentAssignmentRequest",
    "ToolEnabledRequest",
    "AgentProfileRequest",
    "ConversationCreate",
    "ConversationUpdate",
    "ChatRequest",
    "PlaygroundMessage",
    "PlaygroundTurnRequest",
    "PlaygroundTranscriptionRequest",
    "MeshMessageRequest",
    "MeshConnectRequest",
    "MeshNameRequest",
    "MeshAgentRequest",
]
