"""Router do webhook WhatsApp.

Adaptado de ``ia_amanda_completo``
(``apps/api/amanda_api/modules/whatsapp/router.py``, 716 linhas).
Mantidos, com a mesma lógica: verificação de assinatura Meta
(``X-Hub-Signature-256``) e Evolution (``apikey``) em modo fail-closed;
extração de mensagens nos formatos Meta Cloud API, Evolution API e payload
simples; verificação GET do webhook; debounce de rajadas por remetente;
rate limiting por telefone; lock por telefone; deduplicação por
``external_message_id``; handoff humano; envio manual.
Trocados: ``Clinic``/``Patient``/``AmandaOrchestrator``/SQLAlchemy/LGPD/auth
por ``Business``/``Customer``/``app/whatsapp/flow.py``/``app/store.py``;
download de mídia Meta (áudio/imagem) foi deixado de fora no MVP — ver
``docs/adaptacao.md``.
"""
from __future__ import annotations

import collections
import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse

from app.config import load_default_business, resolve_business
from app.observability import dispatch_operational_alert, log_event
from app.settings import settings
from app.store import STORE, ChatMessage, utc_now
from app.whatsapp.client import WhatsAppClient
from app.whatsapp.flow import handle_incoming_message
from app.whatsapp.lock_manager import get_phone_lock
from app.whatsapp.rate_limiter import phone_rate_limiter
from app.whatsapp.schemas import (
    ChatMessageRead,
    ConversationRead,
    HandoffToggleRequest,
    ManualMessageRequest,
    WebhookAckResponse,
)

router = APIRouter(prefix="/api/v1/whatsapp", tags=["whatsapp"])


@dataclass(frozen=True)
class _IncomingWebhookMessage:
    phone: str
    text: str
    external_message_id: str | None
    customer_name: str | None = None
    media_type: str = "text"
    media_id: str | None = None
    media_url: str | None = None


def _verify_webhook_signature(request: Request, raw_body: bytes) -> None:
    """Valida assinatura Meta (X-Hub-Signature-256) ou Evolution (apikey) em modo fail-closed."""
    meta_secret = settings.whatsapp_app_secret.get_secret_value().strip()
    evo_key = settings.evolution_api_key.get_secret_value().strip()

    sig_header = request.headers.get("x-hub-signature-256", "").strip()
    api_key_header = request.headers.get("apikey", "").strip()

    # 1. Validação Meta Cloud API se segredo configurado ou cabeçalho enviado
    if sig_header:
        if not meta_secret:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Assinatura webhook rejeitada: segredo não configurado.",
            )
        expected_sig = (
            "sha256=" + hmac.new(meta_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        )
        if not hmac.compare_digest(sig_header, expected_sig):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Assinatura X-Hub-Signature-256 inválida.",
            )
        return

    # 2. Validação Evolution API se apikey enviada
    if api_key_header:
        if not evo_key or not hmac.compare_digest(api_key_header, evo_key):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Chave apikey Evolution inválida.",
            )
        return

    # 3. Se segredo estiver configurado ou ambiente for produção -> fail-closed
    if meta_secret or evo_key or settings.is_production:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cabeçalho de assinatura/autenticação do webhook obrigatório.",
        )


def _extract_webhook_messages(payload: dict[str, Any]) -> list[_IncomingWebhookMessage]:
    """Extrai mensagens recebidas no formato Meta Cloud API, Evolution API ou payload simples."""
    extracted: list[_IncomingWebhookMessage] = []

    # Formato Meta Cloud API Oficial
    entries = payload.get("entry")
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            changes = entry.get("changes")
            if not isinstance(changes, list):
                continue
            for change in changes:
                if not isinstance(change, dict):
                    continue
                value = change.get("value")
                if not isinstance(value, dict):
                    continue
                contacts = value.get("contacts")
                contact_name: str | None = None
                if isinstance(contacts, list) and contacts:
                    first_contact = contacts[0]
                    if isinstance(first_contact, dict):
                        profile = first_contact.get("profile")
                        if isinstance(profile, dict) and isinstance(profile.get("name"), str):
                            contact_name = profile["name"]
                messages = value.get("messages")
                if not isinstance(messages, list):
                    continue
                for msg in messages:
                    if not isinstance(msg, dict):
                        continue
                    sender = msg.get("from")
                    msg_id = msg.get("id")
                    msg_type = str(msg.get("type") or "text")
                    text_body = ""
                    media_id: str | None = None

                    if msg_type == "text" and isinstance(msg.get("text"), dict):
                        text_body = str(msg["text"].get("body") or "").strip()
                    elif msg_type == "interactive" and isinstance(msg.get("interactive"), dict):
                        inter = msg["interactive"]
                        btn = inter.get("button_reply") or {}
                        lst = inter.get("list_reply") or {}
                        text_body = str(
                            btn.get("title")
                            or btn.get("id")
                            or lst.get("title")
                            or lst.get("id")
                            or ""
                        ).strip()
                    elif msg_type in {"audio", "voice"}:
                        audio_obj = msg.get(msg_type) or {}
                        media_id = str(audio_obj.get("id") or "") or None
                        text_body = "[Áudio recebido]"
                    elif msg_type in {"image", "document"}:
                        doc_obj = msg.get(msg_type) or {}
                        media_id = str(doc_obj.get("id") or "") or None
                        caption = str(doc_obj.get("caption") or "").strip()
                        text_body = caption or "[Documento/Imagem recebido]"

                    if isinstance(sender, str) and sender.strip() and (text_body or media_id):
                        extracted.append(
                            _IncomingWebhookMessage(
                                phone=sender.strip(),
                                text=text_body,
                                external_message_id=str(msg_id) if msg_id else None,
                                customer_name=contact_name,
                                media_type=msg_type,
                                media_id=media_id,
                            )
                        )
        return extracted

    # Formato Evolution API
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("key"), dict):
        key = data["key"]
        if key.get("fromMe") is True:
            return []
        remote_jid = str(key.get("remoteJid") or "")
        phone = remote_jid.split("@")[0].strip()
        msg_obj = data.get("message")
        text_body = ""
        media_type = "text"
        media_url: str | None = None

        if isinstance(msg_obj, dict):
            if isinstance(msg_obj.get("conversation"), str):
                text_body = msg_obj["conversation"].strip()
            elif isinstance(msg_obj.get("extendedTextMessage"), dict):
                text_body = str(msg_obj["extendedTextMessage"].get("text") or "").strip()
            elif isinstance(msg_obj.get("buttonsResponseMessage"), dict):
                text_body = str(
                    msg_obj["buttonsResponseMessage"].get("selectedButtonId") or ""
                ).strip()
            elif isinstance(msg_obj.get("listResponseMessage"), dict):
                text_body = str(
                    msg_obj["listResponseMessage"].get("singleSelectReply", {}).get("selectedRowId")
                    or ""
                ).strip()
            elif isinstance(msg_obj.get("audioMessage"), dict):
                media_type = "audio"
                media_url = str(msg_obj["audioMessage"].get("url") or "") or None
                text_body = "[Áudio recebido]"
            elif isinstance(msg_obj.get("imageMessage"), dict):
                media_type = "image"
                media_url = str(msg_obj["imageMessage"].get("url") or "") or None
                caption = str(msg_obj["imageMessage"].get("caption") or "").strip()
                text_body = caption or "[Imagem recebida]"

        if phone and (text_body or media_url):
            extracted.append(
                _IncomingWebhookMessage(
                    phone=phone,
                    text=text_body,
                    external_message_id=str(key.get("id")) if key.get("id") else None,
                    customer_name=str(data["pushName"]) if data.get("pushName") else None,
                    media_type=media_type,
                    media_url=media_url,
                )
            )
        return extracted

    # Formato direto simplificado (útil em testes de integração)
    if isinstance(payload.get("phone"), str) and (
        isinstance(payload.get("text"), str) or isinstance(payload.get("message"), str)
    ):
        raw_txt = payload.get("text") if payload.get("text") is not None else payload.get("message")
        extracted.append(
            _IncomingWebhookMessage(
                phone=payload["phone"].strip(),
                text=str(raw_txt).strip(),
                external_message_id=(
                    str(payload["external_message_id"])
                    if payload.get("external_message_id")
                    else None
                ),
                customer_name=str(payload["customer_name"]) if payload.get("customer_name") else None,
                media_type=str(payload.get("media_type") or "text"),
            )
        )

    return extracted


def _serialize_conversation(conv) -> ConversationRead:
    customer = STORE.customers.get(conv.customer_id)
    return ConversationRead(
        id=conv.id,
        business_slug=conv.business_slug,
        customer_id=conv.customer_id,
        customer_name=customer.name if customer else conv.customer_name,
        customer_phone=customer.phone_e164 if customer else conv.customer_phone,
        current_state=conv.current_state,
        confirmed_facts=dict(conv.confirmed_facts or {}),
        pending_fields=list(conv.pending_fields or []),
        human_handoff_active=conv.human_handoff_active,
        handoff_reason=conv.handoff_reason,
        human_request_count=conv.human_request_count,
        last_message_at=conv.last_message_at,
        created_at=conv.created_at,
    )


def _serialize_message(msg: ChatMessage) -> ChatMessageRead:
    return ChatMessageRead(
        id=msg.id,
        conversation_id=msg.conversation_id,
        external_message_id=msg.external_message_id,
        role=msg.role,
        content=msg.content,
        media_type=msg.media_type,
        metadata={},
        created_at=msg.created_at,
    )


@router.get("/webhook", response_class=PlainTextResponse)
async def verify_whatsapp_webhook(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
) -> PlainTextResponse:
    """Verificação oficial de webhook Meta Cloud API usando comparação em tempo constante."""
    expected_token = settings.whatsapp_verify_token.get_secret_value().strip()
    if (
        hub_mode != "subscribe"
        or not hub_verify_token
        or not expected_token
        or not hmac.compare_digest(hub_verify_token, expected_token)
    ):
        log_event("whatsapp_webhook_verify_failed", level="WARNING")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token de verificação do webhook inválido.",
        )
    return PlainTextResponse(content=hub_challenge, status_code=status.HTTP_200_OK)


@router.post("/webhook", response_model=WebhookAckResponse)
async def receive_whatsapp_webhook(
    request: Request,
    business: str | None = Query(default=None),
    business_slug: str | None = Query(default=None),
    business_id: str | None = Query(default=None),
) -> WebhookAckResponse:
    """Recebe mensagens WhatsApp (Meta/Evolution), valida assinatura, deduplica e responde."""
    raw_body = await request.body()
    _verify_webhook_signature(request, raw_body)

    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payload JSON inválido no webhook.",
        ) from exc

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Formato de payload inválido.",
        )

    incoming = _extract_webhook_messages(payload)
    if not incoming:
        return WebhookAckResponse(status="ok", processed=0, deduplicated=0)

    load_default_business()
    slug = business or business_slug or business_id
    display_phone = None
    entries = payload.get("entry")
    if isinstance(entries, list) and entries:
        for ent in entries:
            if not isinstance(ent, dict):
                continue
            for chg in ent.get("changes") or []:
                if not isinstance(chg, dict):
                    continue
                value = chg.get("value") or {}
                metadata = value.get("metadata") or {}
                if metadata.get("display_phone_number"):
                    display_phone = str(metadata["display_phone_number"])
    resolved = resolve_business(slug=slug, display_phone=display_phone)
    if resolved is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Nenhum negócio ativo configurado para receber mensagens.",
        )

    wa_client = WhatsAppClient(provider=resolved.whatsapp_provider)
    processed = 0
    deduplicated = 0

    # Debounce / Agrupamento de mensagens picadas (burst window por remetente)
    grouped_incoming: dict[str, list[_IncomingWebhookMessage]] = collections.defaultdict(list)
    for item in incoming:
        grouped_incoming[item.phone].append(item)

    debounced_items: list[_IncomingWebhookMessage] = []
    for phone, items in grouped_incoming.items():
        if len(items) == 1:
            debounced_items.append(items[0])
        else:
            combined_text = "\n".join(it.text for it in items if it.text)
            last_it = items[-1]
            first_name = next((it.customer_name for it in items if it.customer_name), None)
            debounced_items.append(
                _IncomingWebhookMessage(
                    phone=phone,
                    text=combined_text,
                    external_message_id=last_it.external_message_id,
                    customer_name=first_name,
                    media_type=last_it.media_type,
                    media_id=last_it.media_id,
                    media_url=last_it.media_url,
                )
            )

    for item in debounced_items:
        # Deduplicação idempotente por external_message_id (mesma ideia do Amanda)
        if STORE.is_duplicate(item.external_message_id):
            deduplicated += 1
            continue
        # Rate Limiting por telefone para proteção contra loops e abuse
        if not phone_rate_limiter.is_allowed(item.phone):
            log_event(
                "whatsapp_rate_limited",
                level="WARNING",
                phone=item.phone,
                business_slug=resolved.slug,
            )
            continue

        # Serializa por contato telefônico para evitar race conditions
        async with await get_phone_lock(item.phone):
            customer = STORE.get_or_create_customer(
                resolved.slug, item.phone, item.customer_name
            )
            conversation = STORE.get_or_create_conversation(resolved.slug, customer)
            STORE.add_message(
                ChatMessage(
                    business_slug=resolved.slug,
                    conversation_id=conversation.id,
                    external_message_id=item.external_message_id,
                    role="user",
                    content=item.text,
                    media_type=item.media_type,
                )
            )
            result = await handle_incoming_message(
                resolved,
                conversation,
                item.phone,
                item.text,
                customer_name=item.customer_name,
            )
            # O fluxo muda o estado da conversa em memória (current_state,
            # confirmed_facts, handoff...); grava no banco, se houver.
            STORE.save_conversation(conversation)
            processed += 1
            if result.should_send_whatsapp and result.reply:
                STORE.add_message(
                    ChatMessage(
                        business_slug=resolved.slug,
                        conversation_id=conversation.id,
                        role="assistant",
                        content=result.reply,
                        media_type="text",
                    )
                )
                if not wa_client.is_configured:
                    continue
                try:
                    if result.interactive_buttons:
                        await wa_client.send_interactive_buttons(
                            result.phone_e164,
                            result.reply,
                            result.interactive_buttons,
                        )
                    else:
                        await wa_client.send_text_message(result.phone_e164, result.reply)
                except Exception as exc:  # noqa: BLE001 — falha de envio não derruba o webhook
                    log_event(
                        "whatsapp_send_failed",
                        level="ERROR",
                        business_slug=resolved.slug,
                        conversation_id=str(result.conversation_id),
                        reason=type(exc).__name__,
                    )
                    import asyncio as _asyncio

                    _asyncio.create_task(
                        dispatch_operational_alert(
                            event_type="WHATSAPP_SEND_FAILED",
                            title="⚠️ Falha no Envio de Mensagem WhatsApp",
                            description=f"Telefone: {result.phone_e164}\nMotivo: {type(exc).__name__}",
                            severity="warning",
                            business_slug=resolved.slug,
                            metadata={"conversation_id": str(result.conversation_id)},
                        )
                    )

    return WebhookAckResponse(status="ok", processed=processed, deduplicated=deduplicated)


@router.get("/conversations", response_model=list[ConversationRead])
async def list_conversations(
    business: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> list[ConversationRead]:
    """Lista conversas WhatsApp, isoladas ao negócio (multi-tenant)."""
    load_default_business()
    rows = [
        conv
        for conv in STORE.conversations.values()
        if business is None or conv.business_slug == business
    ]
    rows.sort(key=lambda c: c.last_message_at, reverse=True)
    return [_serialize_conversation(conv) for conv in rows[:limit]]


@router.get("/conversations/{conversation_id}/messages", response_model=list[ChatMessageRead])
async def list_conversation_messages(
    conversation_id: str,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[ChatMessageRead]:
    """Retorna o histórico cronológico de mensagens de uma conversa."""
    conv = STORE.conversations.get(conversation_id)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversa não encontrada.",
        )
    messages = [
        msg for msg in STORE.messages if msg.conversation_id == conv.id
    ]
    messages.sort(key=lambda m: m.created_at)
    return [_serialize_message(msg) for msg in messages[:limit]]


@router.post("/conversations/{conversation_id}/handoff", response_model=ConversationRead)
async def toggle_conversation_handoff(
    conversation_id: str,
    payload: HandoffToggleRequest,
) -> ConversationRead:
    """Ativa ou desativa o modo de Handoff Humano na conversa (pausa/retoma o bot)."""
    conv = STORE.conversations.get(conversation_id)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversa não encontrada.",
        )
    conv.human_handoff_active = payload.active
    conv.handoff_reason = payload.reason
    if payload.active:
        conv.current_state = "HUMAN_HANDOFF"
    elif conv.current_state == "HUMAN_HANDOFF":
        conv.current_state = "GREETING"
    conv.last_message_at = utc_now()
    STORE.save_conversation(conv)
    return _serialize_conversation(conv)


@router.post(
    "/conversations/{conversation_id}/send",
    response_model=ChatMessageRead,
    status_code=status.HTTP_201_CREATED,
)
async def send_manual_message(
    conversation_id: str,
    payload: ManualMessageRequest,
) -> ChatMessageRead:
    """Envia mensagem manual da equipe (dono) — pausa o bot na conversa."""
    conv = STORE.conversations.get(conversation_id)
    if conv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversa não encontrada.",
        )
    conv.human_handoff_active = True
    if not conv.handoff_reason:
        conv.handoff_reason = "Atendimento assumido manualmente via Inbox"
    conv.last_message_at = utc_now()
    STORE.save_conversation(conv)
    msg = ChatMessage(
        business_slug=conv.business_slug,
        conversation_id=conv.id,
        external_message_id=None,
        role="human_agent",
        content=payload.content.strip(),
        media_type="text",
    )
    STORE.add_message(msg)
    business = STORE.businesses.get(conv.business_slug)
    wa_client = WhatsAppClient(
        provider=business.whatsapp_provider if business else "evolution"
    )
    if wa_client.is_configured:
        try:
            await wa_client.send_text_message(conv.customer_phone, msg.content)
        except Exception as exc:  # noqa: BLE001
            log_event(
                "whatsapp_manual_send_failed",
                level="WARNING",
                conversation_id=str(conv.id),
                reason=type(exc).__name__,
            )
    return _serialize_message(msg)
