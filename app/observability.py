"""Observabilidade simplificada.

Adaptado de ``ia_amanda_completo`` (``apps/api/amanda_api/observability.py``).
Mantidos: ``log_event`` com mascaramento de PII (telefone) e
``dispatch_operational_alert`` (webhook opcional).
Removidos: métricas Prometheus, middleware de correlação e mascaramento
clínico (CPF, sintomas, prontuário) — fora do escopo da barbearia.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from app.settings import settings

logger = logging.getLogger("whatsapp_barbearias")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

_PHONE_INTERNATIONAL_RE = re.compile(
    r"(?<!\w)\+\d{1,3}[\s.-]?\(?\d{2}\)?[\s.-]?\d{4,5}[\s.-]?\d{4}(?!\w)"
)
_PHONE_BR_FORMATTED_RE = re.compile(
    r"(?<!\w)(?:\(?\d{2}\)?[\s.-])\d{4,5}[\s.-]\d{4}(?!\w)"
)
_PHONE_RAW_BR_RE = re.compile(r"(?<![0-9a-fA-F-])(?:55\d{10,11}|[1-9]\d9?\d{8})(?![0-9a-fA-F-])")


def mask_pii(text: str) -> str:
    """Mascara números de telefone em textos livres antes de qualquer log."""
    masked = _PHONE_INTERNATIONAL_RE.sub("[telefone]", text)
    masked = _PHONE_BR_FORMATTED_RE.sub("[telefone]", masked)
    masked = _PHONE_RAW_BR_RE.sub("[telefone]", masked)
    return masked


def log_event(event: str, level: str = "INFO", **fields: Any) -> None:
    """Registra um evento estruturado (JSON) com PII mascarada."""
    record = {
        "event": event,
        "level": level,
        "timestamp": datetime.now(UTC).isoformat(),
        **{k: mask_pii(str(v)) for k, v in fields.items()},
    }
    message = json.dumps(record, ensure_ascii=False)
    if level.upper() == "ERROR":
        logger.error(message)
    elif level.upper() == "WARNING":
        logger.warning(message)
    else:
        logger.info(message)


async def dispatch_operational_alert(
    *,
    event_type: str,
    title: str,
    description: str,
    severity: str = "warning",
    business_slug: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Dispara alerta operacional para o webhook configurado (se houver).

    Sem webhook configurado, apenas registra o alerta no log — o MVP
    continua funcionando.
    """
    url = settings.alert_webhook_url.get_secret_value().strip()
    if not url:
        log_event(
            "operational_alert",
            level="WARNING" if severity != "info" else "INFO",
            event_type=event_type,
            title=title,
            business_slug=business_slug or "",
        )
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(
                url,
                json={
                    "event_type": event_type,
                    "title": title,
                    "description": mask_pii(description),
                    "severity": severity,
                    "business_slug": business_slug,
                    "metadata": metadata or {},
                },
            )
    except Exception as exc:  # noqa: BLE001 — alerta não pode derrubar o fluxo
        log_event(
            "operational_alert_failed",
            level="WARNING",
            event_type=event_type,
            reason=type(exc).__name__,
        )
