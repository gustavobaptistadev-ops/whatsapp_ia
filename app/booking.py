"""Agendamento — compatibilidade com o MVP inicial.

A lógica agora vive em ``app/agenda/service.py`` (``AgendaService``,
portado do ``ia_amanda_completo``). Este módulo mantém as funções
``book_slot`` e ``list_free_slots`` usadas pelo MVP inicial.
"""
from __future__ import annotations

from datetime import date

from app.agenda.service import AgendaService, next_free_slots
from app.config import load_default_business, resolve_business


async def book_slot(date: str, time: str, customer: str, service: str):
    """Agenda um horário. Trava o slot para não duplicar (ver agenda/service.py)."""
    business = resolve_business()
    if business is None:
        return {"ok": False, "error": "Negócio não encontrado."}
    try:
        appointment = await AgendaService.book_slot(
            business,
            day=date.fromisoformat(date),
            time_str=time,
            customer_phone=customer,
            service=service,
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "date": appointment.date,
        "time": appointment.time,
        "customer": customer,
        "service": appointment.service,
        "message": f"Agendado: {appointment.service} dia {appointment.date} às {appointment.time} para {customer}.",
    }


def list_free_slots():
    """Horários livres de hoje (atalho do MVP inicial)."""
    business = load_default_business()
    return next_free_slots(business, date.today())
