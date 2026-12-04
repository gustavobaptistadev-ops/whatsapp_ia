"""Agendamento com trava de slot.

No ia_amanda_completo a trava é pessimista no banco
(with_for_update() + rollback). Aqui, no MVP, a trava é em memória;
na Semana 2, trocar por banco (mesma lógica do Amanda).
"""
from datetime import date as _date

_BOOKED = set()


def list_free_slots():
    return ["10:00", "11:00", "14:00", "15:00", "16:00", "17:00"]


def book_slot(date: str, time: str, customer: str, service: str):
    key = (date, time)
    if key in _BOOKED:
        return {"ok": False, "error": "Horário já ocupado, escolha outro."}
    _BOOKED.add(key)
    return {
        "ok": True,
        "date": date,
        "time": time,
        "customer": customer,
        "service": service,
        "message": f"Agendado: {service} dia {date} às {time} para {customer}.",
    }
