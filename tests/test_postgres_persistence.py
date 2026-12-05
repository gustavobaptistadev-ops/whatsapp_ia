"""Testes de persistência em Postgres (Item 1 da evolução).

Só rodam com um Postgres de verdade — por isso são pulados sem
``TEST_DATABASE_URL`` (os 17 testes normais continuam sem banco):
    TEST_DATABASE_URL=postgresql://tamarcado:senha@127.0.0.1:5432/tamarcado_test \
        python -m pytest tests/test_postgres_persistence.py -q

O teste de reinício usa dois processos separados (ver
``scripts/verify_postgres.py``): o primeiro agenda e morre, o segundo
sobe do zero e tem que encontrar o agendamento no banco.
"""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

DSN = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not DSN, reason="sem TEST_DATABASE_URL — teste de Postgres pulado"
)


def test_postgres_store_roundtrip() -> None:
    """Grava tudo num store, abre outro do zero e confere que voltou."""
    from app.db.postgres_store import PostgresStore
    from app.store import (
        Appointment,
        Business,
        ChatMessage,
        Conversation,
        Customer,
        FollowUpTask,
        Service,
        WaitlistEntry,
    )

    store = PostgresStore(DSN)
    try:
        store.reset()
        business = Business(
            slug="barbearia-teste",
            name="Barbearia Teste",
            address="Águas Claras",
            hours="seg a sáb, 9h às 20h",
            services=[Service(name="Corte", price=45, minutes=40)],
        )
        store.businesses[business.slug] = business
        store.save_business(business)

        customer = store.get_or_create_customer(
            business.slug, "5561999612495", "Teste")
        conversation = store.get_or_create_conversation(business.slug, customer)
        conversation.current_state = "CONFIRM"
        conversation.confirmed_facts = {"service": "Corte"}
        store.save_conversation(conversation)
        store.add_message(ChatMessage(
            business_slug=business.slug, conversation_id=conversation.id,
            external_message_id="wamid.teste1", role="user", content="oi",
        ))
        assert store.is_duplicate("wamid.teste1") is True

        appointment = Appointment(
            business_slug=business.slug, customer_id=customer.id,
            customer_phone=customer.phone_e164, customer_name="Teste",
            service="Corte", date="2026-12-07", time="14:00",
            duration_minutes=40, status="CONFIRMED",
        )
        store.appointments[appointment.id] = appointment
        store.save_appointment(appointment)
        task = FollowUpTask(
            appointment_id=appointment.id, business_slug=business.slug,
            customer_phone=customer.phone_e164, kind="D1",
            message_template="lembrete",
        )
        store.followups[task.id] = task
        store.save_followup(task)
        entry = WaitlistEntry(
            business_slug=business.slug, customer_phone="5561999988888",
            service="Corte",
        )
        store.waitlist[entry.id] = entry
        store.save_waitlist(entry)
    finally:
        store.close()

    # Novo store, do zero: tudo tem que estar no banco.
    reloaded = PostgresStore(DSN)
    try:
        assert reloaded.businesses["barbearia-teste"].services[0].price == 45
        assert reloaded.customers[customer.id].name == "Teste"
        conv = reloaded.conversations[conversation.id]
        assert conv.current_state == "CONFIRM"
        assert conv.confirmed_facts == {"service": "Corte"}
        assert len(reloaded.messages) == 1
        assert reloaded.messages[0].external_message_id == "wamid.teste1"
        assert reloaded.is_duplicate("wamid.teste1") is True
        appt = reloaded.appointments[appointment.id]
        assert (appt.date, appt.time, appt.status) == ("2026-12-07", "14:00", "CONFIRMED")
        assert reloaded.is_slot_booked("barbearia-teste", "2026-12-07", "14:00") is True
        assert len(reloaded.followups) == 1
        assert len(reloaded.waitlist) == 1
    finally:
        reloaded.close()


def test_postgres_unique_slot_rejects_second_booking() -> None:
    """O índice único do banco recusa o segundo agendamento no mesmo slot."""
    from app.db.postgres_store import PostgresStore
    from app.store import Appointment, Business, Service

    store = PostgresStore(DSN)
    try:
        store.reset()
        business = Business(
            slug="barbearia-teste", name="Barbearia Teste", address="",
            hours="", services=[Service(name="Corte", price=45, minutes=40)],
        )
        store.businesses[business.slug] = business
        store.save_business(business)
        first = Appointment(
            business_slug=business.slug, customer_phone="5561999612495",
            service="Corte", date="2026-12-07", time="14:00", status="CONFIRMED",
        )
        store.appointments[first.id] = first
        store.save_appointment(first)
        second = Appointment(
            business_slug=business.slug, customer_phone="5561999988888",
            service="Corte", date="2026-12-07", time="14:00", status="CONFIRMED",
        )
        with pytest.raises(ValueError, match="Horário já ocupado"):
            store.save_appointment(second)
    finally:
        store.close()


def test_postgres_restart_survives_booking(tmp_path) -> None:
    """Dois processos: o primeiro agenda e morre; o segundo encontra o agendamento."""
    env = dict(os.environ)
    env["DATABASE_URL"] = DSN
    project = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    python = sys.executable

    # Limpa o banco antes do teste.
    from app.db.postgres_store import PostgresStore

    store = PostgresStore(DSN)
    store.reset()
    store.close()

    book = subprocess.run(
        [python, "scripts/verify_postgres.py", "book"],
        cwd=project, env=env, capture_output=True, text=True, timeout=120,
    )
    assert book.returncode == 0, book.stdout + book.stderr
    check = subprocess.run(
        [python, "scripts/verify_postgres.py", "check"],
        cwd=project, env=env, capture_output=True, text=True, timeout=120,
    )
    assert check.returncode == 0, check.stdout + check.stderr
    assert "sobreviveu ao reinício" in check.stdout
