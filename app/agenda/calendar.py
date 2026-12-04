from __future__ import annotations

import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta

from icalendar import Alarm, Calendar, Event


def generate_google_calendar_url(
    *,
    professional_name: str,
    service_name: str,
    business_name: str,
    business_address: str,
    start_time: datetime,
    duration_minutes: int = 30,
) -> str:
    """Gera link de 1 clique para inclusão no Google Agenda do cliente."""
    st = start_time if start_time.tzinfo is not None else start_time.replace(tzinfo=UTC)
    end_time = st + timedelta(minutes=duration_minutes)
    fmt = "%Y%m%dT%H%M%SZ"
    dates_param = f"{st.strftime(fmt)}/{end_time.strftime(fmt)}"
    title = f"{service_name} com {professional_name} — {business_name}"
    details = (
        f"{service_name} com {professional_name}.\n"
        f"Local: {business_address}\n\n"
        "Aviso: chegue 10 minutos antes do horário."
    )
    base = "https://calendar.google.com/calendar/render"
    params = {
        "action": "TEMPLATE",
        "text": title,
        "dates": dates_param,
        "details": details,
        "location": business_address or business_name,
    }
    return f"{base}?{urllib.parse.urlencode(params)}"


def generate_ics_content(
    *,
    appointment_id: uuid.UUID | str,
    professional_name: str,
    service_name: str,
    business_name: str,
    business_address: str,
    start_time: datetime,
    duration_minutes: int = 30,
) -> bytes:
    """Gera arquivo padrão iCalendar (RFC 5545) compatível com Apple Calendar, Google e Outlook."""
    st = start_time if start_time.tzinfo is not None else start_time.replace(tzinfo=UTC)
    end_time = st + timedelta(minutes=duration_minutes)

    cal = Calendar()
    cal.add("prodid", "-//Automacao WhatsApp Barbearias//PT-BR")
    cal.add("version", "2.0")
    cal.add("calscale", "GREGORIAN")
    cal.add("method", "REQUEST")

    event = Event()
    event.add("summary", f"{service_name} com {professional_name} - {business_name}")
    event.add("dtstart", st)
    event.add("dtend", end_time)
    event.add("location", business_address or business_name)
    event.add(
        "description",
        (
            f"{service_name} com {professional_name}.\n"
            "Pré-consulta de enfermagem programada 15 minutos antes.\n"
            f"Clínica: {clinic_name}"
        ),
    )
    event.add("uid", f"{appointment_id}@whatsapp-barbearias")
    event.add("status", "CONFIRMED")

    # Alarme anti-no-show nativo 24h antes
    alarm_24h = Alarm()
    alarm_24h.add("action", "DISPLAY")
    alarm_24h.add("trigger", timedelta(hours=-24))
    alarm_24h.add("description", f"Lembrete: {service_name} amanhã com {professional_name}")
    event.add_component(alarm_24h)

    # Alarme anti-no-show nativo 2h antes
    alarm_2h = Alarm()
    alarm_2h.add("action", "DISPLAY")
    alarm_2h.add("trigger", timedelta(hours=-2))
    alarm_2h.add("description", f"Lembrete: {service_name} em 2 horas com {professional_name}")
    event.add_component(alarm_2h)

    cal.add_component(event)
    return bytes(cal.to_ical())
