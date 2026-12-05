"""Testes da evolução de experiência (docs/experiencia.md).

Cliente no WhatsApp: dia da semana, horário ocupado com alternativa,
reagendar, "meu horário" e handoff após 2 mensagens sem entender.
Dono no painel: agenda de hoje, concluir/falta em 1 toque.
"""
from __future__ import annotations

import json
import os
from datetime import date, timedelta

os.environ.setdefault("WHATSAPP_VERIFY_TOKEN", "test-verify-token")
os.environ.setdefault("APP_ENV", "testing")

from fastapi.testclient import TestClient

from app.config import load_default_business
from app.main import app
from app.store import STORE
from app.whatsapp.flow import _parse_day

client = TestClient(app)

_phone_counter = [0]
CURRENT_PHONE = "5561991112222"


def _reset():
    """Limpa o store e usa um telefone novo — o rate limiter é 25/min/telefone."""
    global CURRENT_PHONE
    _phone_counter[0] += 1
    CURRENT_PHONE = f"556199{_phone_counter[0]:06d}"
    STORE.reset()
    load_default_business()


def _meta(text: str, message_id: str):
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "entry-1",
            "changes": [{
                "field": "messages",
                "value": {
                    "contacts": [{"profile": {"name": "João Teste"}}],
                    "messages": [{
                        "from": CURRENT_PHONE, "id": message_id,
                        "type": "text", "text": {"body": text},
                    }],
                },
            }],
        }],
    }
    return client.post(
        "/api/v1/whatsapp/webhook",
        content=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )


def _book_tomorrow_10h():
    """Agenda Corte amanhã às 10h pelo fluxo e devolve o agendamento."""
    _reset()
    assert _post("agendar", "wamid.e1").json()["processed"] == 1
    assert _post("Corte", "wamid.e2").json()["processed"] == 1
    assert _post("amanhã", "wamid.e3").json()["processed"] == 1
    assert _post("10:00", "wamid.e4").json()["processed"] == 1
    assert _post("sim", "wamid.e5").json()["processed"] == 1
    assert len(STORE.appointments) == 1
    return next(iter(STORE.appointments.values()))


def _post(text: str, message_id: str):
    return _meta(text, message_id)


def test_parse_day_accepts_weekday() -> None:
    """'sábado' vira o próximo sábado (ou hoje, se hoje for sábado)."""
    parsed = _parse_day("sábado")
    assert parsed is not None
    assert parsed.weekday() == 5
    assert parsed >= date.today()
    assert _parse_day("segunda").weekday() == 0


def test_occupied_slot_offers_nearest_alternative() -> None:
    """Horário ocupado: o bot oferece o livre mais próximo, não só 'escolha outro'."""
    _book_tomorrow_10h()
    # Nova conversa, mesmo telefone: o fluxo recomeça, mas o slot está ocupado.
    _reset()
    # Rebook com outro telefone para ocupar o slot, sem tocar na conversa de teste.
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert client.post("/api/v1/agenda/book", json={
        "date": tomorrow, "time": "10:00",
        "customer_phone": "5561999998888", "service": "Corte",
    }).status_code == 201
    assert _post("agendar", "wamid.o1").json()["processed"] == 1
    assert _post("Corte", "wamid.o2").json()["processed"] == 1
    assert _post("amanhã", "wamid.o3").json()["processed"] == 1
    _post("10:00", "wamid.o4")
    reply = STORE.messages[-1].content
    assert "ocupado" in reply
    assert "09:00" in reply  # livre mais próximo das 10h (09h, mesma distância que 11h, vem antes)


def test_reschedule_cancels_and_restarts() -> None:
    """'reagendar' cancela o atual e recomeça a escolha do dia, mantendo o serviço."""
    appt = _book_tomorrow_10h()
    _post("reagendar", "wamid.r1")
    reply = STORE.messages[-1].content
    assert "remarcar" in reply and "Corte" in reply
    assert STORE.appointments[appt.id].status == "CANCELLED"
    assert _post("amanhã", "wamid.r2").json()["processed"] == 1
    assert "Horários livres" in STORE.messages[-1].content


def test_my_booking_shows_current_appointment() -> None:
    """'meu horário' mostra o agendamento ativo com dia e hora."""
    appt = _book_tomorrow_10h()
    _post("meu horário", "wamid.m1")
    reply = STORE.messages[-1].content
    assert "Corte" in reply and "10:00" in reply
    day, month = appt.date[8:], appt.date[5:7]
    assert f"{day}/{month}" in reply


def test_handoff_after_two_misunderstandings() -> None:
    """2 mensagens seguidas sem entender chamam o dono."""
    _reset()
    assert _post("agendar", "wamid.h1").json()["processed"] == 1
    _post("xyz123", "wamid.h2")
    assert "Não achei" in STORE.messages[-1].content
    _post("abc999", "wamid.h3")
    assert "dono" in STORE.messages[-1].content
    conv = next(iter(STORE.conversations.values()))
    assert conv.human_handoff_active is True
    assert conv.current_state == "HUMAN_HANDOFF"


def test_cancel_by_phone_without_facts() -> None:
    """'cancelar' funciona mesmo sem o agendamento estar nos fatos da conversa."""
    appt = _book_tomorrow_10h()
    # Simula conversa nova (fatos vazios) do mesmo telefone.
    for conv in STORE.conversations.values():
        conv.confirmed_facts = {}
        conv.current_state = "GREETING"
    _post("cancelar", "wamid.c1")
    assert "Cancelado" in STORE.messages[-1].content
    assert STORE.appointments[appt.id].status == "CANCELLED"


def test_reminder_template_has_reschedule_instructions() -> None:
    """Lembrete diz como reagendar/cancelar respondendo no WhatsApp."""
    appt = _book_tomorrow_10h()
    templates = [t.message_template for t in STORE.followups.values()]
    assert templates
    assert any("REAGENDAR" in t and "CANCELAR" in t for t in templates)


def test_panel_today_and_owner_actions() -> None:
    """Painel mostra a agenda de hoje e concluir/falta em 1 toque."""
    appt = _book_tomorrow_10h()
    # Move o agendamento para hoje, para aparecer na agenda de hoje.
    appt.date = date.today().isoformat()
    resp = client.get("/panel")
    assert resp.status_code == 200
    assert "Agenda de hoje" in resp.text
    assert "Precisam de atenção" in resp.text
    assert "Corte" in resp.text

    done = client.post(f"/api/v1/agenda/appointments/{appt.id}/complete")
    assert done.status_code == 200
    assert done.json()["status"] == "COMPLETED"

    # Concluído não pode virar falta.
    assert client.post(f"/api/v1/agenda/appointments/{appt.id}/no-show").status_code == 404

    # Falta: agenda outro e marca.
    appt2 = _book_tomorrow_10h()
    missed = client.post(f"/api/v1/agenda/appointments/{appt2.id}/no-show")
    assert missed.status_code == 200
    assert missed.json()["status"] == "NO_SHOW"
