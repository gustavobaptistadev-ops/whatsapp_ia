"""Lembretes — compatibilidade com o MVP inicial.

A lógica agora vive em ``app/followup/worker.py`` (portado do
``ia_amanda_completo``): ``schedule_reminders`` cria as tarefas D-1 e 2h,
``process_due_followups`` dispara as vencidas. Este módulo mantém as
funções ``reminders_due`` e ``reminder_text`` usadas pelo MVP inicial.
"""
from __future__ import annotations

from app.followup.worker import schedule_reminders
from app.store import STORE

__all__ = ["reminders_due", "reminder_text", "schedule_reminders"]


def reminders_due(appointments, now):
    """Retorna os agendamentos que precisam de lembrete agora (janela D-1 / 2h)."""
    due = []
    for appt in appointments:
        when = appt.get("when") if isinstance(appt, dict) else getattr(appt, "start", None)
        if when is None:
            continue
        hours_before = (when - now).total_seconds() / 3600
        if 23 <= hours_before <= 25 or 1.5 <= hours_before <= 2.5:
            due.append(appt)
    return due


def reminder_text(appt):
    """Texto do lembrete de um agendamento."""
    if isinstance(appt, dict):
        return (
            f"Olá {appt.get('customer', '')}! Lembrando seu horário na "
            f"{appt.get('business', '')}: {appt.get('service', '')} dia "
            f"{appt.get('date', '')} às {appt.get('time', '')}."
        )
    business = STORE.businesses.get(appt.business_slug)
    name = business.name if business else "Barbearia"
    return (
        f"Olá {appt.customer_name or ''}! Lembrando seu horário na "
        f"{name}: {appt.service} dia {appt.date} às {appt.time}."
    )
