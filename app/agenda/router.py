"""Router REST da agenda.

Adaptado de ``ia_amanda_completo``
(``apps/api/amanda_api/modules/agenda/router.py``).
Mantidos: busca de slots, criação e cancelamento de agendamento.
Trocados: SQLAlchemy/auth/LGPD por ``app/store.py``; ``doctor`` por
``professional``; ``specialty`` por ``service``.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.agenda.service import AgendaService, SlotSearchResult
from app.agenda.waitlist import WaitlistService
from app.config import load_default_business, resolve_business
from app.followup.worker import schedule_reminders

router = APIRouter(prefix="/api/v1/agenda", tags=["agenda"])


class AppointmentCreate(BaseModel):
    """Payload de criação de agendamento."""

    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: str = Field(pattern=r"^\d{2}:\d{2}$")
    customer_phone: str
    customer_name: str | None = None
    service: str = ""
    professional: str | None = None


class AppointmentRead(BaseModel):
    """Representação de agendamento."""

    id: str
    business_slug: str
    customer_phone: str
    customer_name: str | None = None
    service: str
    professional: str | None = None
    date: str
    time: str
    status: str
    calendar_url: str | None = None


def _to_read(appointment) -> AppointmentRead:
    return AppointmentRead(
        id=appointment.id,
        business_slug=appointment.business_slug,
        customer_phone=appointment.customer_phone,
        customer_name=appointment.customer_name,
        service=appointment.service,
        professional=appointment.professional,
        date=appointment.date,
        time=appointment.time,
        status=appointment.status,
        calendar_url=appointment.calendar_url,
    )


@router.get("/slots")
async def list_slots(
    business: str | None = Query(default=None),
    date_: str = Query(default=None, alias="date"),
    period: str | None = Query(default=None),
    preferred_hour: int | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=50),
):
    """Retorna horários exatos disponíveis e a alternativa mais próxima."""
    resolved = resolve_business(slug=business)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Negócio não encontrado.")
    day = date.fromisoformat(date_) if date_ else date.today()
    result: SlotSearchResult = AgendaService.find_available_slots(
        resolved,
        day,
        period=period,
        preferred_hour=preferred_hour,
        limit=limit,
    )
    response: dict = {
        "business": resolved.slug,
        "date": day.isoformat(),
        "exact_slots": [item.start.strftime("%H:%M") for item in result.exact_slots],
        "nearest_alternative": (
            result.nearest_alternative.start.strftime("%H:%M")
            if result.nearest_alternative
            else None
        ),
    }
    return response


@router.post("/book", response_model=AppointmentRead, status_code=201)
async def book_appointment(
    payload: AppointmentCreate,
    business: str | None = Query(default=None),
):
    """Agenda um horário (com trava anti-conflito)."""
    resolved = resolve_business(slug=business)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Negócio não encontrado.")
    try:
        appointment = await AgendaService.book_slot(
            resolved,
            day=date.fromisoformat(payload.date),
            time_str=payload.time,
            customer_phone=payload.customer_phone,
            customer_name=payload.customer_name,
            service=payload.service,
            professional=payload.professional,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    schedule_reminders(appointment.id)
    return _to_read(appointment)


@router.post("/appointments/{appointment_id}/cancel", response_model=AppointmentRead)
async def cancel_appointment(appointment_id: str):
    """Cancela um agendamento, libera o horário e oferece à lista de espera."""
    appointment = AgendaService.cancel_appointment(appointment_id)
    if appointment is None:
        raise HTTPException(status_code=404, detail="Agendamento não encontrado.")
    business = resolve_business(slug=appointment.business_slug)
    if business is not None:
        WaitlistService.offer_freed_slot(business, appointment)
    return _to_read(appointment)


@router.post("/appointments/{appointment_id}/complete", response_model=AppointmentRead)
async def complete_appointment(appointment_id: str):
    """Marca um agendamento como concluído (1 toque no painel do dono)."""
    appointment = AgendaService.mark_appointment(appointment_id, "COMPLETED")
    if appointment is None:
        raise HTTPException(
            status_code=404, detail="Agendamento confirmado não encontrado."
        )
    return _to_read(appointment)


@router.post("/appointments/{appointment_id}/no-show", response_model=AppointmentRead)
async def no_show_appointment(appointment_id: str):
    """Marca um agendamento como falta (1 toque no painel do dono)."""
    appointment = AgendaService.mark_appointment(appointment_id, "NO_SHOW")
    if appointment is None:
        raise HTTPException(
            status_code=404, detail="Agendamento confirmado não encontrado."
        )
    return _to_read(appointment)


@router.get("/appointments", response_model=list[AppointmentRead])
async def list_appointments(
    business: str | None = Query(default=None),
    date_: str | None = Query(default=None, alias="date"),
):
    """Lista agendamentos confirmados do negócio, opcionalmente de um dia."""
    load_default_business()
    day = date.fromisoformat(date_) if date_ else None
    resolved = resolve_business(slug=business)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Negócio não encontrado.")
    return [_to_read(a) for a in AgendaService.list_appointments(resolved.slug, day)]
