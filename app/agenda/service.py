"""Serviço de agenda — fonte da verdade de disponibilidade e reserva.

Adaptado de ``ia_amanda_completo``
(``apps/api/amanda_api/modules/agenda/service.py``).
Mantidos: ``infer_period``, busca de slots exatos + alternativa mais próxima,
reserva anti-conflito e cancelamento.
Trocados: SQLAlchemy/``TimeSlot``/``Doctor``/``Appointment`` por ``app/store.py``
em memória; ``specialty`` por ``service``; ``doctor`` por ``professional``
(barbeiro); sem ``record_audit`` LGPD nem ``FollowUpTask`` do banco — os
lembretes são criados em ``app/followup/worker.py``.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from app.config import load_default_business
from app.store import STORE, Appointment, Business, utc_now

from .calendar import generate_google_calendar_url


def _ensure_utc(dt: datetime) -> datetime:
    """Garante datetime timezone-aware em UTC (mesma ideia do Amanda)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def infer_period(dt: datetime) -> str:
    """Classifica período do dia (manha | tarde | noite) a partir da hora."""
    hour = dt.hour
    if hour < 12:
        return "manha"
    if hour < 18:
        return "tarde"
    return "noite"


def normalize_text(text: str) -> str:
    """Normaliza texto (sem acentos, minúsculas) — mesma ideia do ``triage.safety``."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower().strip()


def _slots_for_day(business: Business, day: date) -> list[datetime]:
    """Gera os horários do dia a partir do horário de funcionamento do negócio."""
    start = datetime.combine(day, time(hour=business.open_hour), tzinfo=UTC)
    end = datetime.combine(day, time(hour=business.close_hour), tzinfo=UTC)
    slots: list[datetime] = []
    current = start
    while current + timedelta(minutes=business.slot_minutes) <= end:
        slots.append(current)
        current += timedelta(minutes=business.slot_minutes)
    return slots


@dataclass
class AvailableSlotInfo:
    """Horário disponível com o profissional (quando informado)."""

    start: datetime
    professional: str | None = None


@dataclass
class SlotSearchResult:
    """Resultado de busca na agenda com horários exatos e alternativa mais próxima."""

    exact_slots: list[AvailableSlotInfo] = field(default_factory=list)
    nearest_alternative: AvailableSlotInfo | None = None


class AgendaService:
    """Serviço de fonte da verdade para disponibilidade e reserva anti-conflito."""

    @staticmethod
    def find_available_slots(
        business: Business,
        day: date,
        *,
        service: str | None = None,
        period: str | None = None,
        preferred_hour: int | None = None,
        professional: str | None = None,
        limit: int = 10,
    ) -> SlotSearchResult:
        """Retorna horários exatos disponíveis e a alternativa mais próxima."""
        now = datetime.now(UTC)
        candidates: list[AvailableSlotInfo] = []
        for start in _slots_for_day(business, day):
            if start < now - timedelta(minutes=1):
                continue
            hhmm = start.strftime("%H:%M")
            if STORE.is_slot_booked(business.slug, day.isoformat(), hhmm):
                continue
            candidates.append(AvailableSlotInfo(start=start, professional=professional))

        norm_period = normalize_text(period) if period else None

        def _matches_exact(item: AvailableSlotInfo) -> bool:
            if norm_period and normalize_text(infer_period(item.start)) != norm_period:
                return False
            if preferred_hour is not None and item.start.hour != preferred_hour:
                return False
            return True

        exact = [item for item in candidates if _matches_exact(item)][:limit]
        nearest: AvailableSlotInfo | None = None
        if not exact and candidates:
            if preferred_hour is not None:
                nearest = min(
                    candidates,
                    key=lambda item: (abs(item.start.hour - preferred_hour), item.start),
                )
            else:
                nearest = candidates[0]
        return SlotSearchResult(exact_slots=exact, nearest_alternative=nearest)

    @staticmethod
    async def book_slot(
        business: Business,
        *,
        day: date,
        time_str: str,
        customer_phone: str,
        customer_name: str | None = None,
        service: str = "",
        professional: str | None = None,
    ) -> Appointment:
        """Reserva um horário com trava anti-conflito.

        A trava é o lock por slot de ``app/store.py`` — o equivalente em memória
        da trava pessimista do Amanda (``with_for_update()`` + rollback).
        """
        load_default_business()
        lock = await STORE.slot_lock(business.slug, day.isoformat(), time_str)
        async with lock:
            if STORE.is_slot_booked(business.slug, day.isoformat(), time_str):
                raise ValueError("Horário já ocupado, escolha outro.")
            hour, minute = (int(p) for p in time_str.split(":"))
            start = datetime.combine(day, time(hour=hour, minute=minute), tzinfo=UTC)
            if start < datetime.now(UTC) - timedelta(minutes=1):
                raise ValueError("Não dá para agendar um horário no passado.")
            svc = business.service_by_name(service) if service else None
            duration = svc.minutes if svc else business.slot_minutes
            appointment = Appointment(
                business_slug=business.slug,
                customer_phone=customer_phone,
                customer_name=customer_name,
                service=service or (business.services[0].name if business.services else ""),
                professional=professional,
                date=day.isoformat(),
                time=time_str,
                start=start,
                duration_minutes=duration,
                status="CONFIRMED",
            )
            appointment.calendar_url = generate_google_calendar_url(
                professional_name=professional or business.name,
                service_name=appointment.service,
                business_name=business.name,
                business_address=business.address,
                start_time=start,
                duration_minutes=duration,
            )
            STORE.appointments[appointment.id] = appointment
            try:
                STORE.save_appointment(appointment)
            except ValueError:
                # O banco recusou (índice único de slot): desfaz a reserva
                # em memória para os dois lados concordarem.
                del STORE.appointments[appointment.id]
                raise
            return appointment

    @staticmethod
    def cancel_appointment(appointment_id: str) -> Appointment | None:
        """Cancela um agendamento e libera o horário."""
        appointment = STORE.appointments.get(appointment_id)
        if appointment is None or appointment.status == "CANCELLED":
            return None
        appointment.status = "CANCELLED"
        for task in STORE.followups.values():
            if task.appointment_id == appointment_id and task.status == "PENDING":
                task.status = "CANCELLED"
                STORE.save_followup(task)
        STORE.save_appointment(appointment)
        return appointment

    @staticmethod
    def mark_appointment(appointment_id: str, status: str) -> Appointment | None:
        """Marca um agendamento como CONCLUÍDO (COMPLETED) ou FALTA (NO_SHOW).

        Só vale para agendamento confirmado; cancelado não volta.
        """
        if status not in {"COMPLETED", "NO_SHOW"}:
            raise ValueError("Status inválido para marcar no painel.")
        appointment = STORE.appointments.get(appointment_id)
        if appointment is None or appointment.status != "CONFIRMED":
            return None
        appointment.status = status
        STORE.save_appointment(appointment)
        return appointment

    @staticmethod
    def list_appointments(
        business_slug: str,
        day: date | None = None,
        *,
        statuses: frozenset[str] | None = None,
    ) -> list[Appointment]:
        """Lista agendamentos do negócio, opcionalmente de um dia.

        Por padrão só CONFIRMED (comportamento da API); o painel usa
        ``statuses`` para mostrar também concluídos e faltas.
        """
        wanted = statuses if statuses is not None else frozenset({"CONFIRMED"})
        items = [
            a
            for a in STORE.appointments.values()
            if a.business_slug == business_slug and a.status in wanted
        ]
        if day is not None:
            items = [a for a in items if a.date == day.isoformat()]
        return sorted(items, key=lambda a: (a.date, a.time))


def next_free_slots(business: Business, day: date, limit: int = 6) -> list[str]:
    """Atalho usado pelo fluxo de WhatsApp: horários livres em HH:MM."""
    result = AgendaService.find_available_slots(business, day, limit=limit)
    return [item.start.strftime("%H:%M") for item in result.exact_slots]
