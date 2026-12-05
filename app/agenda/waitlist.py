"""Lista de espera ativa — recuperação de horários cancelados.

Adaptado de ``ia_amanda_completo``
(``apps/api/amanda_api/modules/agenda/waitlist_service.py``).
Mantidos: deduplicação de entradas ativas, oferta do slot liberado ao
próximo elegível (mesmo serviço, período compatível), expiração de ofertas
estagnadas.
Trocados: SQLAlchemy/``WaitlistEntry``/``Patient``/``Clinic`` por
``app/store.py``; ``specialty`` por ``service``; ``doctor`` por ``professional``.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.observability import log_event
from app.store import STORE, Appointment, Business, WaitlistEntry, utc_now

OFFER_TTL_MINUTES = 60


class WaitlistService:
    """Serviço de fila de espera ativa para horários cancelados."""

    @staticmethod
    def add_to_waitlist(
        business: Business,
        customer_phone: str,
        service: str,
        *,
        preferred_period: str = "qualquer",
    ) -> WaitlistEntry:
        """Insere cliente na fila de espera com deduplicação de entradas ativas."""
        for entry in STORE.waitlist.values():
            if (
                entry.business_slug == business.slug
                and entry.customer_phone == customer_phone
                and entry.service == service
                and entry.status in {"WAITING", "OFFERED"}
            ):
                return entry
        entry = WaitlistEntry(
            business_slug=business.slug,
            customer_phone=customer_phone,
            service=service,
            preferred_period=preferred_period,
            status="WAITING",
        )
        STORE.waitlist[entry.id] = entry
        STORE.save_waitlist(entry)
        log_event(
            "waitlist_entry_created",
            business_slug=business.slug,
            service=service,
        )
        return entry

    @staticmethod
    def offer_freed_slot(
        business: Business,
        freed: Appointment,
    ) -> WaitlistEntry | None:
        """Oferta o horário liberado ao próximo cliente elegível da fila.

        Não oferece horários no passado ou a menos de 20 minutos de acontecer.
        """
        now = utc_now()
        if freed.start is None or freed.start <= now + timedelta(minutes=20):
            return None
        hour = freed.start.hour
        slot_period = "manha" if hour < 12 else ("tarde" if hour < 18 else "noite")
        for entry in sorted(STORE.waitlist.values(), key=lambda e: e.created_at):
            if entry.business_slug != business.slug or entry.status != "WAITING":
                continue
            if entry.service != freed.service:
                continue
            if entry.preferred_period not in {"qualquer", slot_period}:
                continue
            entry.status = "OFFERED"
            entry.offer_expires_at = now + timedelta(minutes=OFFER_TTL_MINUTES)
            STORE.save_waitlist(entry)
            log_event(
                "waitlist_offer_sent",
                business_slug=business.slug,
                service=freed.service,
            )
            return entry
        return None

    @staticmethod
    def expire_stale_offers() -> int:
        """Expira ofertas estagnadas e devolve a fila para WAITING."""
        now = datetime.now(UTC)
        expired = 0
        for entry in STORE.waitlist.values():
            if (
                entry.status == "OFFERED"
                and entry.offer_expires_at is not None
                and entry.offer_expires_at <= now
            ):
                entry.status = "WAITING"
                entry.offer_expires_at = None
                STORE.save_waitlist(entry)
                expired += 1
        if expired:
            log_event("waitlist_offers_expired", count=expired)
        return expired
