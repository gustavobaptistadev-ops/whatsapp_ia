"""Worker de lembretes em segundo plano (D-1 e 2h antes).

Adaptado de ``ia_amanda_completo``
(``apps/api/amanda_api/modules/followup/worker.py``).
Mantidos: ciclo único ``process_due_followups`` (limite 25 por ciclo, envia
via ``WhatsAppClient``, marca SENT/FAILED) e o loop ``run_followup_worker``
com ``asyncio.Event`` de parada; ao fim do ciclo, expira ofertas de lista
de espera estagnadas.
Trocados: SQLAlchemy/``FollowUpTask``/``Patient``/``Clinic`` por
``app/store.py``; sem checagem de anonimização/opt-out clínico — o cliente
da barbearia sai da lista ao cancelar o agendamento (as tarefas PENDING
são canceladas junto, ver ``AgendaService.cancel_appointment``).
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app.observability import log_event
from app.store import STORE, FollowUpTask, utc_now
from app.whatsapp.client import WhatsAppClient

from app.agenda.waitlist import WaitlistService


def schedule_reminders(appointment_id: str) -> list[FollowUpTask]:
    """Cria os lembretes D-1 e 2h de um agendamento confirmado."""
    appointment = STORE.appointments.get(appointment_id)
    if appointment is None or appointment.start is None:
        return []
    business = STORE.businesses.get(appointment.business_slug)
    name = business.name if business else "Barbearia"
    created: list[FollowUpTask] = []
    for kind, delta, label in (
        ("D1", timedelta(days=1), "amanhã"),
        ("H2", timedelta(hours=2), "em 2 horas"),
    ):
        scheduled_for = appointment.start - delta
        if scheduled_for <= utc_now():
            continue
        day_br = appointment.start.strftime("%d/%m")
        task = FollowUpTask(
            appointment_id=appointment.id,
            business_slug=appointment.business_slug,
            customer_phone=appointment.customer_phone,
            kind=kind,
            message_template=(
                f"Olá{', ' + appointment.customer_name if appointment.customer_name else ''}! "
                f"Passando para lembrar: {appointment.service} {label}, "
                f"dia {day_br} às {appointment.time} na {name}. "
                "Se precisar mudar ou cancelar, responda REAGENDAR ou "
                "CANCELAR aqui mesmo. Até lá!"
            ),
            scheduled_for=scheduled_for,
            status="PENDING",
        )
        STORE.followups[task.id] = task
        STORE.save_followup(task)
        created.append(task)
    return created


async def process_due_followups() -> int:
    """Executa um ciclo único de verificação e disparo de lembretes pendentes."""
    processed_count = 0
    now = datetime.now(UTC)
    due = [
        task
        for task in STORE.followups.values()
        if task.status == "PENDING" and task.scheduled_for <= now
    ]
    due.sort(key=lambda task: task.scheduled_for)
    due = due[:25]
    for task in due:
        business = STORE.businesses.get(task.business_slug)
        provider = business.whatsapp_provider if business else "evolution"
        wa_client = WhatsAppClient(provider=provider)
        try:
            await wa_client.send_text_message(task.customer_phone, task.message_template)
            task.status = "SENT"
            STORE.save_followup(task)
            processed_count += 1
            log_event(
                "followup_dispatched",
                business_slug=task.business_slug,
                task_id=task.id,
                kind=task.kind,
            )
        except Exception as exc:  # noqa: BLE001 — um lembrete não pode parar o ciclo
            task.status = "FAILED"
            STORE.save_followup(task)
            log_event(
                "followup_dispatch_failed",
                level="WARNING",
                business_slug=task.business_slug,
                task_id=task.id,
                kind=task.kind,
                reason=type(exc).__name__,
            )
    WaitlistService.expire_stale_offers()
    return processed_count


async def run_followup_worker(
    stop_event: asyncio.Event,
    poll_interval_seconds: int = 60,
) -> None:
    """Loop assíncrono contínuo de background para envio de lembretes anti-no-show."""
    log_event("followup_worker_started", poll_interval=poll_interval_seconds)
    while not stop_event.is_set():
        try:
            await process_due_followups()
        except Exception as exc:  # noqa: BLE001 — o worker não pode morrer
            log_event("followup_worker_unhandled_error", level="ERROR", reason=type(exc).__name__)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_seconds)
        except TimeoutError:
            pass
    log_event("followup_worker_stopped")
