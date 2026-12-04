"""Automação de WhatsApp para barbearias e salões — MVP.

Base: ia_amanda_completo (webhook Evolution, roteamento multi-tenant,
botões interativos). Simplificado para: preço, horários, agendamento e lembrete.
"""
from fastapi import FastAPI, Request

from .booking import book_slot, list_free_slots
from .config import BUSINESS

app = FastAPI(title="Automacao WhatsApp — Barbearias")


@app.get("/health")
def health():
    return {"status": "ok", "business": BUSINESS["name"]}


@app.post("/webhook/whatsapp")
async def whatsapp_webhook(request: Request):
    payload = await request.json()
    # Formato Evolution API: evento inbound {message_id, from, type, body, ts}
    text = (payload.get("body") or "").strip().lower()
    sender = payload.get("from", "")

    if "preço" in text or "preco" in text or "valor" in text:
        services = "\n".join(
            f"- {s['name']}: R$ {s['price']}" for s in BUSINESS["services"]
        )
        return {"to": sender, "reply": f"Preços — {BUSINESS['name']}:\n{services}"}

    if "horário" in text or "horario" in text or "abre" in text:
        return {
            "to": sender,
            "reply": f"Horários: {BUSINESS['hours']}. Endereço: {BUSINESS['address']}",
        }

    if "agendar" in text:
        slots = list_free_slots()
        return {
            "to": sender,
            "reply": "Horários livres hoje:\n" + "\n".join(slots)
            + "\nResponda com o horário que você quer, ex: 14:00",
        }

    # Não entendeu: passar para o dono
    return {
        "to": sender,
        "reply": "Não entendi, vou chamar o dono aqui no WhatsApp.",
        "handoff_to_owner": BUSINESS["owner_phone"],
    }


@app.post("/book")
def book(date: str, time: str, customer: str, service: str):
    """Agenda um horário. Trava o slot para não duplicar (ver booking.py)."""
    return book_slot(date=date, time=time, customer=customer, service=service)
