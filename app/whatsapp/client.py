from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from typing import Any
from urllib.parse import urlparse

import httpx

from app.settings import settings
from app.observability import log_event

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
        "instance-data",
    }
)
_BLOCKED_SUFFIXES: tuple[str, ...] = (".local", ".internal", ".localhost")
_MAX_MEDIA_BYTES = 15 * 1024 * 1024
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def _is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Verifica se o endereço IP pertence a faixas privadas, loopback, link-local ou reservadas."""
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _check_dns_sync(hostname: str, port: int) -> None:
    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        for info in addr_infos:
            raw_addr = info[4][0]
            resolved_ip = ipaddress.ip_address(raw_addr)
            if _is_blocked_ip(resolved_ip):
                raise ValueError("Hostname resolve para endereço IP interno bloqueado (anti-SSRF).")
    except socket.gaierror:
        pass


def validate_media_url(url: str) -> str:
    """Valida URL de mídia contra SSRF (exige HTTPS e bloqueia IPs/hosts privados/metadata)."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError("URL de mídia deve utilizar exclusivamente o protocolo HTTPS.")
    if parsed.username or parsed.password:
        raise ValueError("URL de mídia não pode conter credenciais embutidas.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL de mídia sem hostname válido.")
    if hostname in _BLOCKED_HOSTNAMES or any(hostname.endswith(sfx) for sfx in _BLOCKED_SUFFIXES):
        raise ValueError("Hostname bloqueado por política anti-SSRF.")

    # Verifica IP literal (IPv4/IPv6)
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_blocked_ip(literal_ip):
            raise ValueError("Endereço IP privado, loopback ou link-local bloqueado (anti-SSRF).")
        return cleaned

    _check_dns_sync(hostname, parsed.port or 443)
    return cleaned


async def validate_media_url_async(url: str) -> str:
    """Valida URL de mídia contra SSRF de forma assíncrona não-bloqueante no event loop."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError("URL de mídia deve utilizar exclusivamente o protocolo HTTPS.")
    if parsed.username or parsed.password:
        raise ValueError("URL de mídia não pode conter credenciais embutidas.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL de mídia sem hostname válido.")
    if hostname in _BLOCKED_HOSTNAMES or any(hostname.endswith(sfx) for sfx in _BLOCKED_SUFFIXES):
        raise ValueError("Hostname bloqueado por política anti-SSRF.")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_blocked_ip(literal_ip):
            raise ValueError("Endereço IP privado, loopback ou link-local bloqueado (anti-SSRF).")
        return cleaned

    await asyncio.to_thread(_check_dns_sync, hostname, parsed.port or 443)
    return cleaned


def split_human_messages(text: str, max_chars: int = 380) -> list[str]:
    """Divide respostas longas em blocos naturais de WhatsApp preservando listas e frases."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    paragraphs = [part.strip() for part in cleaned.split("\n\n") if part.strip()]
    chunks: list[str] = []
    current = ""

    for paragraph in paragraphs:
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if len(candidate) <= max_chars:
            current = candidate
            continue

        if current:
            chunks.append(current)
            current = ""

        if len(paragraph) <= max_chars:
            current = paragraph
            continue

        sentences = _SENTENCE_SPLIT_RE.split(paragraph)
        for sentence in sentences:
            part = sentence.strip()
            if not part:
                continue
            cand = f"{current} {part}" if current else part
            if len(cand) <= max_chars:
                current = cand
            else:
                if current:
                    chunks.append(current)
                current = part

    if current:
        chunks.append(current)

    return chunks if chunks else [cleaned]


class WhatsAppClient:
    """Cliente assíncrono híbrido para Meta Cloud API Oficial e Evolution API."""

    def __init__(
        self,
        *,
        provider: str | None = None,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.provider = (provider or settings.whatsapp_provider or "meta_cloud").strip().lower()
        self._timeout = httpx.Timeout(timeout_seconds, connect=5.0)

    @property
    def is_configured(self) -> bool:
        """Indica se há credenciais ativas para envio real via WhatsApp."""
        if self.provider == "evolution":
            return bool(
                settings.evolution_api_url.strip()
                and settings.evolution_api_key.get_secret_value().strip()
            )
        return bool(
            settings.whatsapp_phone_number_id.strip()
            and settings.whatsapp_access_token.get_secret_value().strip()
        )

    async def send_typing_indicator(self, phone_e164: str) -> None:
        """Envia indicador de digitação ('composing') quando suportado pelo provedor."""
        if not self.is_configured:
            return

        digits = re.sub(r"\D+", "", phone_e164)
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                if self.provider == "evolution":
                    base_url = settings.evolution_api_url.rstrip("/")
                    url = f"{base_url}/chat/sendPresence/{settings.evolution_instance_name}"
                    await client.post(
                        url,
                        headers={"apikey": settings.evolution_api_key.get_secret_value()},
                        json={"number": digits, "presence": "composing", "delay": 1200},
                    )
        except Exception as exc:
            log_event(
                "whatsapp_typing_indicator_failed",
                level="WARNING",
                provider=self.provider,
                reason=type(exc).__name__,
            )

    async def send_text_message(self, phone_e164: str, text: str) -> list[dict[str, Any]]:
        """Quebra resposta em blocos naturais e envia via Meta Cloud ou Evolution API."""
        chunks = split_human_messages(text)
        if not chunks:
            return []

        if not self.is_configured:
            return [{"status": "dry_run", "provider": self.provider, "chunks": len(chunks)}]

        digits = re.sub(r"\D+", "", phone_e164)
        await self.send_typing_indicator(phone_e164)
        results: list[dict[str, Any]] = []

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            for chunk in chunks:
                if self.provider == "evolution":
                    base_url = settings.evolution_api_url.rstrip("/")
                    url = f"{base_url}/message/sendText/{settings.evolution_instance_name}"
                    response = await client.post(
                        url,
                        headers={"apikey": settings.evolution_api_key.get_secret_value()},
                        json={"number": digits, "text": chunk},
                    )
                else:
                    url = (
                        f"https://graph.facebook.com/{settings.whatsapp_api_version}/"
                        f"{settings.whatsapp_phone_number_id}/messages"
                    )
                    response = await client.post(
                        url,
                        headers={
                            "Authorization": (
                                f"Bearer {settings.whatsapp_access_token.get_secret_value()}"
                            ),
                            "Content-Type": "application/json",
                        },
                        json={
                            "messaging_product": "whatsapp",
                            "to": digits,
                            "type": "text",
                            "text": {"body": chunk},
                        },
                    )
                response.raise_for_status()
                results.append({"status_code": response.status_code, "provider": self.provider})

        return results

    async def send_interactive_buttons(
        self,
        phone_e164: str,
        body_text: str,
        buttons: list[tuple[str, str]],
    ) -> list[dict[str, Any]]:
        """Envia mensagem interativa com botões de resposta rápida (Meta/Evolution)."""
        if not buttons or len(buttons) > 3 or not self.is_configured:
            # Fallback para mensagem de texto normal
            options_text = "\n".join(f"[{i+1}] {title}" for i, (_, title) in enumerate(buttons))
            full = f"{body_text}\n\n{options_text}" if options_text else body_text
            return await self.send_text_message(phone_e164, full)

        digits = re.sub(r"\D+", "", phone_e164)
        await self.send_typing_indicator(phone_e164)

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            if self.provider == "evolution":
                base_url = settings.evolution_api_url.rstrip("/")
                url = f"{base_url}/message/sendButtons/{settings.evolution_instance_name}"
                evo_buttons = [
                    {"buttonId": b_id, "buttonText": {"displayText": b_title[:20]}, "type": 1}
                    for b_id, b_title in buttons
                ]
                try:
                    response = await client.post(
                        url,
                        headers={"apikey": settings.evolution_api_key.get_secret_value()},
                        json={
                            "number": digits,
                            "title": "Opções",
                            "description": body_text,
                            "buttons": evo_buttons,
                        },
                    )
                    if response.status_code < 400:
                        return [{"status_code": response.status_code, "provider": self.provider}]
                except Exception as exc:
                    log_event("whatsapp_evo_buttons_failed", level="WARNING", reason=str(exc))
                options_text = "\n".join(f"[{i+1}] {t}" for i, (_, t) in enumerate(buttons))
                return await self.send_text_message(phone_e164, f"{body_text}\n\n{options_text}")
            else:
                url = (
                    f"https://graph.facebook.com/{settings.whatsapp_api_version}/"
                    f"{settings.whatsapp_phone_number_id}/messages"
                )
                btn_objs = [
                    {
                        "type": "reply",
                        "reply": {
                            "id": b_id[:256],
                            "title": b_title[:20],
                        },
                    }
                    for b_id, b_title in buttons
                ]
                try:
                    response = await client.post(
                        url,
                        headers={
                            "Authorization": (
                                f"Bearer {settings.whatsapp_access_token.get_secret_value()}"
                            ),
                            "Content-Type": "application/json",
                        },
                        json={
                            "messaging_product": "whatsapp",
                            "to": digits,
                            "type": "interactive",
                            "interactive": {
                                "type": "button",
                                "body": {"text": body_text},
                                "action": {"buttons": btn_objs},
                            },
                        },
                    )
                    if response.status_code < 400:
                        return [{"status_code": response.status_code, "provider": self.provider}]
                except Exception as exc:
                    log_event("whatsapp_meta_buttons_failed", level="WARNING", reason=str(exc))
                options_text = "\n".join(f"[{i+1}] {t}" for i, (_, t) in enumerate(buttons))
                return await self.send_text_message(phone_e164, f"{body_text}\n\n{options_text}")

    async def download_media(
        self,
        media_url: str,
        *,
        bearer_token: str | None = None,
    ) -> tuple[bytes, str]:
        """Baixa mídia autenticada após validação estrita anti-SSRF e isolamento de tokens."""
        safe_url = await validate_media_url_async(media_url)
        parsed = urlparse(safe_url)
        target_host = (parsed.hostname or "").lower()

        # SEC-02: Bearer token é enviado EXCLUSIVAMENTE para CDNs oficiais Meta ou Evolution API
        is_official_meta = any(
            target_host == domain or target_host.endswith("." + domain)
            for domain in ("fbcdn.net", "facebook.com", "whatsapp.net", "whatsapp.com")
        )
        is_evolution = (
            bool(settings.evolution_api_url)
            and bool(urlparse(settings.evolution_api_url).hostname)
            and target_host == (urlparse(settings.evolution_api_url).hostname or "").lower()
        )

        headers: dict[str, str] = {}
        token = (
            bearer_token
            if bearer_token is not None
            else settings.whatsapp_access_token.get_secret_value()
        )
        if token.strip() and (is_official_meta or is_evolution):
            headers["Authorization"] = f"Bearer {token.strip()}"

        async with httpx.AsyncClient(timeout=self._timeout, follow_redirects=False) as client:
            response = await client.get(safe_url, headers=headers)
            response.raise_for_status()
            content = response.content
            if len(content) > _MAX_MEDIA_BYTES:
                raise ValueError("Arquivo de mídia excede o limite máximo permitido (15 MB).")
            content_type = response.headers.get("content-type", "application/octet-stream")
            return content, content_type.split(";")[0].strip()
