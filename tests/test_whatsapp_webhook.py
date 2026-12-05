"""Testes do webhook WhatsApp e da agenda.

Adaptado de ``ia_amanda_completo`` (``apps/api/tests/test_whatsapp_webhook.py``).
Mantidos: verificação GET do webhook (token válido/inválido) e o payload
Meta de texto. Trocados: sem DB, sem auth, sem Gemini — o fluxo é o da
barbearia (serviço -> dia -> hora -> confirmação) e o store é em memória.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os

os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "test-verify-token")
os.environ.setdefault("APP_ENV", "testing")

import pytest
from fastapi.testclient import TestClient

from app.config import load_default_business
from app.main import app
from app.store import STORE

client = TestClient(app)


@pytest.fixture(autouse=True)
def _reset_store():
    STORE.reset()
    load_default_business()
    yield
    STORE.reset()


def _meta_text_payload(*, sender_phone: str, message_id: str, text_body: str) -> bytes:
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "entry-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "contacts": [{"profile": {"name": "João Teste"}}],
                            "messages": [
                                {
                                    "from": sender_phone,
                                    "id": message_id,
                                    "type": "text",
                                    "text": {"body": text_body},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    return json.dumps(payload).encode("utf-8")


def _post_meta(text: str, message_id: str = "wamid.1", phone: str = "5561991112222"):
    return client.post(
        "/api/v1/whatsapp/webhook",
        content=_meta_text_payload(
            sender_phone=phone, message_id=message_id, text_body=text
        ),
        headers={"Content-Type": "application/json"},
    )


def test_webhook_get_verification_valid_and_invalid() -> None:
    """GET /api/v1/whatsapp/webhook retorna hub.challenge com token válido e 403 se inválido."""
    ok_resp = client.get(
        "/api/v1/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-verify-token",
            "hub.challenge": "challenge-987654",
        },
    )
    assert ok_resp.status_code == 200
    assert ok_resp.text == "challenge-987654"

    bad_resp = client.get(
        "/api/v1/whatsapp/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "challenge-987654",
        },
    )
    assert bad_resp.status_code == 403


def test_webhook_menu_and_prices() -> None:
    """'oi' devolve o menu e 'preço' devolve a tabela de serviços."""
    resp = _post_meta("oi", message_id="wamid.menu")
    assert resp.status_code == 200
    assert resp.json()["processed"] == 1

    resp = _post_meta("qual o preço?", message_id="wamid.preco")
    assert resp.status_code == 200
    assert len(STORE.messages) >= 2
    last_reply = STORE.messages[-1].content
    assert "Corte" in last_reply and "R$ 40" in last_reply


def test_webhook_full_booking_flow() -> None:
    """Fluxo completo: agendar -> serviço -> amanhã -> hora -> confirmar."""
    assert _post_meta("agendar", message_id="wamid.b1").json()["processed"] == 1
    assert _post_meta("Corte", message_id="wamid.b2").json()["processed"] == 1
    assert _post_meta("amanhã", message_id="wamid.b3").json()["processed"] == 1
    resp = _post_meta("10:00", message_id="wamid.b4")
    assert resp.status_code == 200
    assert "Confirmar" in STORE.messages[-1].content
    resp = _post_meta("sim", message_id="wamid.b5")
    assert resp.status_code == 200
    assert "Agendado!" in STORE.messages[-1].content
    assert len(STORE.appointments) == 1
    appointment = next(iter(STORE.appointments.values()))
    assert appointment.service == "Corte"
    assert appointment.status == "CONFIRMED"
    # Lembrete 2h criado; o D-1 só existe se "amanhã 10h" estiver a mais de
    # 24h da hora do teste (depende da hora do dia — de madrugada, sim).
    assert "H2" in {t.kind for t in STORE.followups.values()}
    assert {t.kind for t in STORE.followups.values()} <= {"D1", "H2"}


def test_schedule_reminders_creates_d1_and_h2() -> None:
    """Agendamento com 3 dias de antecedência cria os dois lembretes."""
    from datetime import date, timedelta

    from app.agenda.service import AgendaService
    from app.followup.worker import schedule_reminders

    business = load_default_business()
    day = date.today() + timedelta(days=3)
    import asyncio

    appointment = asyncio.run(
        AgendaService.book_slot(
            business,
            day=day,
            time_str="10:00",
            customer_phone="5561991112222",
            service="Corte",
        )
    )
    tasks = schedule_reminders(appointment.id)
    assert {t.kind for t in tasks} == {"D1", "H2"}


def test_webhook_deduplicates_same_message_id() -> None:
    """O mesmo external_message_id duas vezes só é processado uma vez."""
    assert _post_meta("oi", message_id="wamid.dup").json()["processed"] == 1
    second = _post_meta("oi", message_id="wamid.dup")
    assert second.json()["processed"] == 0
    assert second.json()["deduplicated"] == 1


def test_booking_conflict_returns_409() -> None:
    """Dois agendamentos no mesmo horário: o segundo é recusado (409)."""
    from datetime import date, timedelta

    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    payload = {
        "date": tomorrow,
        "time": "10:00",
        "customer_phone": "5561991112222",
        "customer_name": "João",
        "service": "Corte",
    }
    first = client.post("/api/v1/agenda/book", json=payload)
    assert first.status_code == 201
    second = client.post("/api/v1/agenda/book", json=payload)
    assert second.status_code == 409


def test_second_business_has_separate_agenda() -> None:
    """Multi-tenant: o segundo negócio tem agenda separada do primeiro."""
    created = client.post(
        "/api/v1/businesses",
        json={
            "slug": "barbearia-2",
            "name": "Barbearia 2",
            "whatsapp_phone": "5561988888888",
            "owner_phone": "5561988888888",
            "services": [{"name": "Corte", "price": 40, "minutes": 40}],
        },
    )
    assert created.status_code == 201

    from datetime import date, timedelta

    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    payload = {
        "date": tomorrow,
        "time": "10:00",
        "customer_phone": "5561991112222",
        "service": "Corte",
    }
    assert client.post("/api/v1/agenda/book", json=payload).status_code == 201
    second = client.post(
        "/api/v1/agenda/book?business=barbearia-2", json=payload
    )
    assert second.status_code == 201  # mesmo horário, negócio diferente: pode
    assert len(STORE.appointments) == 2


def test_panel_lists_businesses() -> None:
    """GET /panel devolve a página do painel com o negócio padrão."""
    resp = client.get("/panel")
    assert resp.status_code == 200
    assert "Barbearia Teste Águas Claras" in resp.text


def test_human_handoff_when_customer_asks_for_owner() -> None:
    """'Quero falar com o dono' ativa o handoff humano na conversa."""
    resp = _post_meta("quero falar com o dono", message_id="wamid.handoff")
    assert resp.status_code == 200
    assert resp.json()["processed"] == 1
    conversation = next(iter(STORE.conversations.values()))
    assert conversation.human_handoff_active is True
    assert conversation.current_state == "HUMAN_HANDOFF"
    assert "dono" in STORE.messages[-1].content
