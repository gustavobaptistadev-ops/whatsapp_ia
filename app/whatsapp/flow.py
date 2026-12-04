"""Fluxo de conversa da barbearia — substitui o ``AmandaOrchestrator``.

No Amanda, quem decidia a resposta era o orquestrador com Gemini + RAG clínico
(1.373 linhas, triagem, SOAP, segurança clínica). Para a barbearia o fluxo é
determinístico e não precisa de LLM: serviço -> dia -> hora -> confirmação.

Estados (mesmos nomes de estado do Amanda, adaptados):
GREETING -> ASK_SERVICE -> ASK_DAY -> ASK_TIME -> CONFIRM -> DONE.
HUMAN_HANDOFF quando o cliente pede o dono ou o bot não entende 2 vezes.

Botões interativos: no máximo 3, como no ``WhatsAppClient`` do Amanda.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from app.agenda.service import AgendaService, next_free_slots, normalize_text
from app.config import load_default_business
from app.followup.worker import schedule_reminders
from app.store import STORE, Business, Conversation, utc_now


@dataclass
class FlowResult:
    """Resultado do fluxo — o equivalente ao resultado do orquestrador do Amanda."""

    reply: str
    phone_e164: str
    interactive_buttons: list[tuple[str, str]] | None = None
    should_send_whatsapp: bool = True
    deduplicated: bool = False
    conversation_id: str = ""


def _normalize(text: str) -> str:
    return normalize_text(text)


def _match_service(business: Business, text: str) -> str | None:
    norm = _normalize(text)
    for service in business.services:
        if _normalize(service.name) in norm or norm in _normalize(service.name):
            return service.name
    # número da lista de botões: "1", "2", "3"
    if norm.isdigit():
        index = int(norm) - 1
        if 0 <= index < len(business.services):
            return business.services[index].name
    return None


def _parse_day(text: str) -> date | None:
    """Aceita 'hoje', 'amanhã', 'amanha' ou DD/MM."""
    norm = _normalize(text)
    today = datetime.now(UTC).date()
    if "hoje" in norm:
        return today
    if "amanha" in norm:
        return today + timedelta(days=1)
    match = re.search(r"(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", text)
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        year = int(match.group(3)) if match.group(3) else today.year
        try:
            parsed = date(year, month, day)
        except ValueError:
            return None
        if parsed < today:
            parsed = date(year + 1, month, day)
        return parsed
    return None


def _parse_time(text: str) -> str | None:
    match = re.search(r"(\d{1,2})[:h](\d{2})", text)
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}"
    match = re.search(r"\b(\d{1,2})\s*(?:h|horas?)\b", text)
    if match:
        return f"{int(match.group(1)):02d}:00"
    return None


def _prices_text(business: Business) -> str:
    services = "\n".join(
        f"- {s.name}: R$ {s.price} ({s.minutes} min)" for s in business.services
    )
    return f"Preços — {business.name}:\n{services}"


def _hours_text(business: Business) -> str:
    return (
        f"Horários: {business.hours}. Endereço: {business.address}."
    )


def _service_buttons(business: Business) -> list[tuple[str, str]]:
    return [
        (f"svc:{s.name}", s.name[:20]) for s in business.services[:3]
    ]


async def handle_incoming_message(
    business: Business,
    conversation: Conversation,
    phone: str,
    text: str,
    *,
    customer_name: str | None = None,
) -> FlowResult:
    """Processa uma mensagem do cliente e devolve a resposta do fluxo."""
    load_default_business()
    clean = (text or "").strip()
    norm = _normalize(clean)
    facts = conversation.confirmed_facts
    state = conversation.current_state
    conversation.last_message_at = utc_now()
    if customer_name and not conversation.customer_name:
        conversation.customer_name = customer_name

    def result(reply: str, **kwargs) -> FlowResult:
        return FlowResult(
            reply=reply,
            phone_e164=phone,
            conversation_id=conversation.id,
            **kwargs,
        )

    # Pedido de humano a qualquer momento
    if any(word in norm for word in ("humano", "atendente", "dono", "falar com")):
        conversation.human_handoff_active = True
        conversation.handoff_reason = "Cliente pediu atendimento humano"
        conversation.current_state = "HUMAN_HANDOFF"
        conversation.human_request_count += 1
        return result(
            "Claro, vou chamar o dono aqui no WhatsApp. Só um instante.",
        )

    # Cancelamento
    if "cancelar" in norm and facts.get("appointment_id"):
        appointment = AgendaService.cancel_appointment(facts["appointment_id"])
        if appointment is not None:
            conversation.current_state = "GREETING"
            conversation.confirmed_facts = {}
            return result(
                f"Cancelado: {appointment.service} dia {appointment.date} às "
                f"{appointment.time}. Quer agendar outro horário? É só dizer 'agendar'."
            )

    # Intenções diretas, válidas em qualquer estado
    if any(word in norm for word in ("preco", "valor", "tabela")):
        return result(_prices_text(business), interactive_buttons=_service_buttons(business))
    if any(word in norm for word in ("horario", "abre", "funciona", "onde fica", "endereco")):
        return result(_hours_text(business))

    if state in {"GREETING", "DONE"}:
        if "agendar" in norm or "marcar" in norm or "corte" in norm or "barba" in norm:
            service = _match_service(business, clean)
            if service:
                facts["service"] = service
                conversation.current_state = "ASK_DAY"
                return result(
                    f"Boa! {service} — para qual dia? Pode dizer 'hoje', 'amanhã' "
                    "ou uma data, ex: 12/12."
                )
            conversation.current_state = "ASK_SERVICE"
            return result(
                f"Olá! Bem-vindo(a) à {business.name}. Qual serviço você quer?",
                interactive_buttons=_service_buttons(business),
            )
        conversation.current_state = "GREETING"
        return result(
            f"Olá! Bem-vindo(a) à {business.name}. O que você precisa?",
            interactive_buttons=[
                ("menu:precos", "Ver preços"),
                ("menu:horarios", "Ver horários"),
                ("menu:agendar", "Agendar"),
            ],
        )

    if state == "ASK_SERVICE":
        service = _match_service(business, clean)
        if not service:
            return result(
                "Não achei esse serviço. Temos:\n"
                + "\n".join(f"- {s.name}: R$ {s.price}" for s in business.services)
                + "\nQual você quer?",
                interactive_buttons=_service_buttons(business),
            )
        facts["service"] = service
        conversation.current_state = "ASK_DAY"
        return result(
            f"Boa! {service} — para qual dia? Pode dizer 'hoje', 'amanhã' "
            "ou uma data, ex: 12/12."
        )

    if state == "ASK_DAY":
        day = _parse_day(clean)
        if day is None:
            return result(
                "Não entendi o dia. Pode dizer 'hoje', 'amanhã' ou uma data, ex: 12/12?"
            )
        facts["date"] = day.isoformat()
        conversation.current_state = "ASK_TIME"
        slots = next_free_slots(business, day)
        if not slots:
            conversation.current_state = "ASK_DAY"
            return result(
                "Não temos horário livre nesse dia. Quer tentar outro dia?"
            )
        return result(
            f"Horários livres em {day.strftime('%d/%m')}:\n"
            + "\n".join(f"- {slot}" for slot in slots)
            + "\nQual horário você quer?"
        )

    if state == "ASK_TIME":
        time_str = _parse_time(clean)
        if time_str is None:
            return result("Qual horário? Ex: 14:00.")
        facts["time"] = time_str
        conversation.current_state = "CONFIRM"
        return result(
            f"Confirmar: {facts.get('service')} dia {facts.get('date')} às {time_str} "
            f"na {business.name}?\nResponda 'sim' para confirmar ou 'não' para trocar.",
            interactive_buttons=[("confirm:sim", "Confirmar"), ("confirm:nao", "Trocar")],
        )

    if state == "CONFIRM":
        if norm in {"sim", "confirmar", "confirm:sim", "pode confirmar", "ok"}:
            day = date.fromisoformat(facts["date"])
            try:
                appointment = await AgendaService.book_slot(
                    business,
                    day=day,
                    time_str=facts["time"],
                    customer_phone=phone,
                    customer_name=conversation.customer_name,
                    service=facts.get("service", ""),
                )
            except ValueError as exc:
                conversation.current_state = "ASK_TIME"
                return result(f"{exc} Qual outro horário você quer?")
            facts["appointment_id"] = appointment.id
            schedule_reminders(appointment.id)
            conversation.current_state = "DONE"
            reply = (
                f"Agendado! {appointment.service} dia {appointment.date} às "
                f"{appointment.time} na {business.name}. "
                "Vou te lembrar 1 dia antes e 2h antes."
            )
            if appointment.calendar_url:
                reply += f"\nAdicionar no Google Agenda: {appointment.calendar_url}"
            return result(reply)
        conversation.current_state = "ASK_TIME"
        return result("Sem problema. Qual outro horário você quer?")

    # Estado desconhecido: volta ao menu
    conversation.current_state = "GREETING"
    return result(
        f"Olá! Bem-vindo(a) à {business.name}. O que você precisa?",
        interactive_buttons=[
            ("menu:precos", "Ver preços"),
            ("menu:horarios", "Ver horários"),
            ("menu:agendar", "Agendar"),
        ],
    )
