"""Schemas Pydantic do módulo WhatsApp.

Adaptado de ``ia_amanda_completo``
(``apps/api/amanda_api/modules/whatsapp/schemas.py``).
Mantidos os mesmos nomes de modelo e campos; trocados ``clinic_id``/``patient_*``
por ``business_slug``/``customer_*`` e ``uuid.UUID`` por ``str`` (store em memória).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ConversationRead(BaseModel):
    """Representação de conversa WhatsApp."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    business_slug: str
    customer_id: str
    customer_name: str | None = None
    customer_phone: str | None = None
    current_state: str
    confirmed_facts: dict[str, Any] = Field(default_factory=dict)
    pending_fields: list[str] = Field(default_factory=list)
    human_handoff_active: bool
    handoff_reason: str | None = None
    human_request_count: int
    last_message_at: datetime
    created_at: datetime


class ChatMessageRead(BaseModel):
    """Representação de mensagem WhatsApp."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    external_message_id: str | None = None
    role: str
    content: str
    media_type: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class HandoffToggleRequest(BaseModel):
    """Payload para ativar/desativar handoff humano na conversa."""

    active: bool = True
    reason: str | None = Field(default=None, max_length=255)


class ManualMessageRequest(BaseModel):
    """Payload de envio de mensagem manual pela equipe via Inbox."""

    content: str = Field(min_length=1, max_length=4000)


class WebhookAckResponse(BaseModel):
    """Resposta padrão de processamento do webhook WhatsApp."""

    status: str = "ok"
    processed: int = 0
    deduplicated: int = 0
