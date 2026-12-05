"""Automação de WhatsApp para barbearias e salões — MVP.

Port do ``ia_amanda_completo``: webhook WhatsApp (Meta Cloud + Evolution),
roteamento multi-tenant, botões interativos, rate limiting, debounce,
agendamento com trava de slot e worker de lembretes — adaptados para
barbearia (serviço -> dia -> hora -> confirmação), sem triagem clínica,
RAG ou banco de dados (store em memória, ver ``app/store.py`` — com
``DATABASE_URL`` o store vira Postgres, ver ``app/db/``).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.agenda.router import router as agenda_router
from app.agenda.service import AgendaService
from app.config import load_default_business
from app.followup.worker import run_followup_worker, schedule_reminders
from app.panel import router as panel_router
from app.settings import settings
from app.store import STORE
from app.whatsapp.router import router as whatsapp_router

_stop_event: asyncio.Event | None = None
_worker_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Sobe o worker de lembretes se ``RUN_FOLLOWUP_WORKER=true``."""
    global _stop_event, _worker_task
    load_default_business()
    if settings.run_followup_worker:
        _stop_event = asyncio.Event()
        _worker_task = asyncio.create_task(
            run_followup_worker(_stop_event, settings.followup_poll_seconds)
        )
    yield
    if _stop_event is not None:
        _stop_event.set()
    if _worker_task is not None:
        await _worker_task


app = FastAPI(title="Automacao WhatsApp — Barbearias", lifespan=lifespan)
app.include_router(whatsapp_router)
app.include_router(agenda_router)
app.include_router(panel_router)


@app.get("/health")
def health():
    load_default_business()
    return {
        "status": "ok",
        "businesses": sorted(STORE.businesses),
        "store": STORE.backend,
    }


@app.post("/book")
async def book(date: str, time: str, customer: str, service: str, business: str | None = None):
    """Compatibilidade com o MVP inicial: agenda um horário e cria lembretes."""
    from datetime import date as _date

    from app.config import resolve_business

    resolved = resolve_business(slug=business)
    if resolved is None:
        return {"ok": False, "error": "Negócio não encontrado."}
    try:
        appointment = await AgendaService.book_slot(
            resolved,
            day=_date.fromisoformat(date),
            time_str=time,
            customer_phone=customer,
            service=service,
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    schedule_reminders(appointment.id)
    return {
        "ok": True,
        "date": appointment.date,
        "time": appointment.time,
        "customer": customer,
        "service": appointment.service,
        "message": f"Agendado: {appointment.service} dia {appointment.date} às {appointment.time}.",
        "calendar_url": appointment.calendar_url,
    }
