"""Fluxo de conversa da barbearia — experiência do cliente no WhatsApp.

Fluxo determinístico, sem LLM: serviço -> dia -> hora -> confirmação.

Experiência desenhada (ver ``docs/experiencia.md``):
- tom acolhedor, com o nome do cliente quando conhecido;
- uma pergunta por vez, sempre com um exemplo de resposta;
- confirmação clara com serviço, preço, dia e hora;
- horário ocupado: oferece o livre mais próximo, em vez de só dizer "escolha outro";
- reagendar e cancelar fáceis a qualquer momento ("reagendar", "cancelar",
  "meu horário");
- o bot não fica insistindo: na 2ª mensagem seguida sem entender, chama o dono
  (``HUMAN_HANDOFF``) — antes só acontecia se o cliente pedisse.

Estados: GREETING -> ASK_SERVICE -> ASK_DAY -> ASK_TIME -> CONFIRM -> DONE.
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
from app.store import STORE, Appointment, Business, Conversation, utc_now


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


_WEEKDAYS = {
    "segunda": 0, "seg": 0,
    "terca": 1, "ter": 1,
    "quarta": 2, "qua": 2,
    "quinta": 3, "qui": 3,
    "sexta": 4, "sex": 4,
    "sabado": 5, "sab": 5,
    "domingo": 6, "dom": 6,
}


def _parse_day(text: str) -> date | None:
    """Aceita 'hoje', 'amanhã', dia da semana ('sábado', 'segunda') ou DD/MM."""
    norm = _normalize(text)
    today = datetime.now(UTC).date()
    if "hoje" in norm:
        return today
    if "amanha" in norm:
        return today + timedelta(days=1)
    for name, weekday in _WEEKDAYS.items():
        if name in norm:
            delta = (weekday - today.weekday()) % 7
            return today + timedelta(days=delta)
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


def _fmt_date(iso_date: str) -> str:
    """'2026-12-07' -> '07/12'."""
    try:
        return date.fromisoformat(iso_date).strftime("%d/%m")
    except ValueError:
        return iso_date


def _service_detail(business: Business, name: str) -> str:
    svc = business.service_by_name(name)
    if svc is None:
        return name
    return f"{svc.name} — R$ {svc.price}, {svc.minutes} min"


def _prices_text(business: Business) -> str:
    services = "\n".join(
        f"- {s.name}: R$ {s.price} ({s.minutes} min)" for s in business.services
    )
    return f"Preços — {business.name}:\n{services}"


def _hours_text(business: Business) -> str:
    return f"Horários: {business.hours}. Endereço: {business.address}."


def _service_buttons(business: Business) -> list[tuple[str, str]]:
    return [(f"svc:{s.name}", s.name[:20]) for s in business.services[:3]]


def _my_appointment(business: Business, phone: str) -> Appointment | None:
    """Agendamento confirmado e futuro do cliente, se houver."""
    today = datetime.now(UTC).date().isoformat()
    candidates = [
        a
        for a in STORE.appointments.values()
        if a.business_slug == business.slug
        and a.customer_phone == phone
        and a.status == "CONFIRMED"
        and a.date >= today
    ]
    if not candidates:
        return None
    return sorted(candidates, key=lambda a: (a.date, a.time))[0]


def _nearest_alternative(business: Business, day: date, hour: int) -> str | None:
    result = AgendaService.find_available_slots(
        business, day, preferred_hour=hour, limit=1
    )
    if result.nearest_alternative is not None:
        return result.nearest_alternative.start.strftime("%H:%M")
    if result.exact_slots:
        return result.exact_slots[0].start.strftime("%H:%M")
    return None


def _booking_summary(business: Business, appointment: Appointment) -> str:
    return (
        f"Seu horário na {business.name}: "
        f"{appointment.service} dia {_fmt_date(appointment.date)} "
        f"às {appointment.time}."
    )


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
    name = conversation.customer_name or customer_name or ""

    def result(reply: str, **kwargs) -> FlowResult:
        return FlowResult(
            reply=reply,
            phone_e164=phone,
            conversation_id=conversation.id,
            **kwargs,
        )

    def _handoff(reason: str) -> FlowResult:
        conversation.human_handoff_active = True
        conversation.handoff_reason = reason
        conversation.current_state = "HUMAN_HANDOFF"
        conversation.human_request_count += 1
        conversation.misunderstood_count = 0
        return result(
            "Vou chamar o dono para te ajudar pessoalmente. "
            "Ele vai responder aqui mesmo, só um instante."
        )

    def _not_understood(reply: str) -> FlowResult:
        """Conta a mensagem sem entender; na 2ª seguida, chama o dono."""
        conversation.misunderstood_count += 1
        if conversation.misunderstood_count >= 2:
            return _handoff("Bot não entendeu 2 mensagens seguidas")
        return result(reply)

    def _understood() -> None:
        conversation.misunderstood_count = 0

    # Já em handoff: o dono atende; "agendar" retoma o bot.
    if state == "HUMAN_HANDOFF":
        if "agendar" in norm or "marcar" in norm:
            conversation.human_handoff_active = False
            conversation.current_state = "ASK_SERVICE"
            _understood()
            return result(
                "Combinado, volto a te ajudar com o agendamento. "
                "Qual serviço você quer?",
                interactive_buttons=_service_buttons(business),
            )
        return result(
            "O dono já foi chamado e vai responder aqui mesmo. "
            "Se preferir, posso continuar te ajudando com preços ou "
            "agendamento — é só dizer 'agendar'."
        )

    # Pedido de humano a qualquer momento
    if any(word in norm for word in ("humano", "atendente", "dono", "falar com")):
        return _handoff("Cliente pediu atendimento humano")

    # Reagendar: cancela o atual e recomeça a escolha do dia, mantendo o serviço.
    if any(word in norm for word in ("reagendar", "remarcar", "mudar horario", "trocar horario", "mudar meu horario")):
        _understood()
        current = _my_appointment(business, phone)
        if current is not None:
            AgendaService.cancel_appointment(current.id)
            facts.clear()
            facts["service"] = current.service
            conversation.current_state = "ASK_DAY"
            return result(
                f"Sem problema, {name + ', ' if name else ''}vamos remarcar "
                f"o {current.service}. Para qual dia? Pode dizer 'hoje', "
                "'amanhã', 'sábado' ou uma data, ex: 12/12."
            )
        conversation.current_state = "ASK_SERVICE"
        return result(
            "Vamos agendar então. Qual serviço você quer?",
            interactive_buttons=_service_buttons(business),
        )

    # Cancelamento — vale o agendamento da conversa ou o do telefone.
    if "cancelar" in norm:
        _understood()
        appointment_id = facts.get("appointment_id")
        appointment = (
            STORE.appointments.get(appointment_id)
            if appointment_id
            else _my_appointment(business, phone)
        )
        if appointment is not None and appointment.status == "CONFIRMED":
            AgendaService.cancel_appointment(appointment.id)
            conversation.current_state = "GREETING"
            conversation.confirmed_facts = {}
            return result(
                f"Cancelado: {appointment.service} dia "
                f"{_fmt_date(appointment.date)} às {appointment.time}. "
                "Quer agendar outro horário? É só dizer 'agendar'."
            )
        return result(
            "Não encontrei um agendamento ativo para cancelar. "
            "Quer agendar um horário? É só dizer 'agendar'."
        )

    # "Meu horário": mostra o agendamento ativo, se houver.
    if any(word in norm for word in ("meu agendamento", "meu horario", "minha agenda", "qual e meu horario")):
        _understood()
        appointment = _my_appointment(business, phone)
        if appointment is None:
            return result(
                "Você não tem um horário marcado por aqui. "
                "Quer agendar? É só dizer 'agendar'."
            )
        return result(
            _booking_summary(business, appointment)
            + " Se precisar mudar, responda 'reagendar'; "
            "para cancelar, responda 'cancelar'."
        )

    # Agradecimento: encerra com carinho, sem voltar ao menu.
    if norm in {"obrigado", "obrigada", "valeu", "brigado", "brigada", "obrigado!", "valeu!"}:
        _understood()
        conversation.current_state = "DONE"
        return result(
            f"Por nada{name and ', ' + name}! Até lá, e qualquer coisa "
            "é só chamar aqui."
        )

    # Intenções diretas, válidas em qualquer estado
    if any(word in norm for word in ("preco", "valor", "tabela")):
        _understood()
        return result(_prices_text(business), interactive_buttons=_service_buttons(business))
    if any(word in norm for word in ("horario", "abre", "funciona", "onde fica", "endereco")):
        _understood()
        return result(_hours_text(business))

    if state in {"GREETING", "DONE"}:
        if "agendar" in norm or "marcar" in norm or "corte" in norm or "barba" in norm:
            service = _match_service(business, clean)
            if service:
                _understood()
                facts["service"] = service
                conversation.current_state = "ASK_DAY"
                return result(
                    f"Boa! {_service_detail(business, service)} — para qual dia? "
                    "Pode dizer 'hoje', 'amanhã', 'sábado' ou uma data, ex: 12/12."
                )
            conversation.current_state = "ASK_SERVICE"
            return result(
                f"Olá{name and ', ' + name}! Bem-vindo(a) à {business.name}. "
                "Qual serviço você quer?",
                interactive_buttons=_service_buttons(business),
            )
        conversation.current_state = "GREETING"
        return result(
            f"Olá{name and ', ' + name}! Bem-vindo(a) à {business.name}. "
            "O que você precisa?",
            interactive_buttons=[
                ("menu:precos", "Ver preços"),
                ("menu:horarios", "Ver horários"),
                ("menu:agendar", "Agendar"),
            ],
        )

    if state == "ASK_SERVICE":
        service = _match_service(business, clean)
        if not service:
            return _not_understood(
                "Não achei esse serviço. Temos:\n"
                + "\n".join(f"- {s.name}: R$ {s.price}" for s in business.services)
                + "\nQual você quer?"
            )
        _understood()
        facts["service"] = service
        conversation.current_state = "ASK_DAY"
        return result(
            f"Boa! {_service_detail(business, service)} — para qual dia? "
            "Pode dizer 'hoje', 'amanhã', 'sábado' ou uma data, ex: 12/12."
        )

    if state == "ASK_DAY":
        day = _parse_day(clean)
        if day is None:
            return _not_understood(
                "Não entendi o dia. Pode dizer 'hoje', 'amanhã', 'sábado' "
                "ou uma data, ex: 12/12?"
            )
        _understood()
        facts["date"] = day.isoformat()
        conversation.current_state = "ASK_TIME"
        slots = next_free_slots(business, day)
        if not slots:
            conversation.current_state = "ASK_DAY"
            return result(
                "Não temos horário livre nesse dia. Quer tentar outro dia?"
            )
        return result(
            f"Horários livres em {_fmt_date(day.isoformat())}:\n"
            + "\n".join(f"- {slot}" for slot in slots)
            + "\nQual horário você quer?"
        )

    if state == "ASK_TIME":
        time_str = _parse_time(clean)
        if time_str is None:
            return _not_understood("Qual horário? Ex: 14:00.")
        if STORE.is_slot_booked(business.slug, facts.get("date", ""), time_str):
            _understood()
            day = date.fromisoformat(facts["date"])
            alt = _nearest_alternative(business, day, int(time_str.split(":")[0]))
            if alt:
                return result(
                    f"Esse horário já está ocupado. O mais próximo livre em "
                    f"{_fmt_date(day.isoformat())} é {alt}. Quer esse horário? "
                    f"Responda {alt} ou escolha outro."
                )
            return result(
                "Esse horário já está ocupado. Quer tentar outro dia?"
            )
        _understood()
        facts["time"] = time_str
        conversation.current_state = "CONFIRM"
        return result(
            f"Confirmar: {_service_detail(business, facts.get('service', ''))} "
            f"dia {_fmt_date(facts.get('date', ''))} às {time_str} "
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
                alt = _nearest_alternative(
                    business, day, int(facts["time"].split(":")[0])
                )
                if alt:
                    return result(
                        f"{exc} O mais próximo livre é {alt}. "
                        f"Quer esse horário? Responda {alt} ou escolha outro."
                    )
                return result(f"{exc} Qual outro horário você quer?")
            facts["appointment_id"] = appointment.id
            schedule_reminders(appointment.id)
            conversation.current_state = "DONE"
            reply = (
                f"Agendado! {appointment.service} dia "
                f"{_fmt_date(appointment.date)} às {appointment.time} "
                f"na {business.name}. "
                "Vou te lembrar 1 dia antes e 2h antes. "
                "Se precisar mudar, responda 'reagendar'."
            )
            if appointment.calendar_url:
                reply += f"\nAdicionar no Google Agenda: {appointment.calendar_url}"
            return result(reply)
        conversation.current_state = "ASK_TIME"
        return result("Sem problema. Qual outro horário você quer?")

    # Estado desconhecido: volta ao menu
    conversation.current_state = "GREETING"
    return result(
        f"Olá{name and ', ' + name}! Bem-vindo(a) à {business.name}. "
        "O que você precisa?",
        interactive_buttons=[
            ("menu:precos", "Ver preços"),
            ("menu:horarios", "Ver horários"),
            ("menu:agendar", "Agendar"),
        ],
    )
