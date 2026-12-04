"""Store em memória — substitui o PostgreSQL/Supabase do Amanda no MVP.

No ``ia_amanda_completo`` conversas, agendamentos e follow-ups vivem em
SQLAlchemy (``Conversation``, ``ChatMessage``, ``Appointment``, ``TimeSlot``,
``Doctor``, ``FollowUpTask``, ``WaitlistEntry``). Aqui o mesmo modelo de dados
existe como dataclasses em memória, com a mesma semântica:

- reserva de slot é atômica sob um lock por negócio+data+hora — o equivalente
  em memória da trava pessimista do Amanda (``with_for_update()`` + rollback);
  em produção, trocar por banco com ``with_for_update(skip_locked=True)``;
- deduplicação idempotente por ``external_message_id`` (mesma ideia do
  ``ChatMessage.external_message_id`` único do Amanda);
- lista de espera com oferta e expiração (mesma ideia do ``WaitlistService``).

O store é um singleton de módulo (``STORE``). Para testes, use ``reset()``.
Em produção com mais de um processo, trocar por banco — ver docs/adaptacao.md.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta


def utc_now() -> datetime:
    """Mesma semântica do ``utc_now`` do ``amanda_api.db_base``."""
    return datetime.now(UTC)


def new_id() -> str:
    return uuid.uuid4().hex[:12]


VALID_APPOINTMENT_STATUSES: frozenset[str] = frozenset(
    {"CONFIRMED", "CANCELLED", "COMPLETED", "NO_SHOW"}
)

VALID_CONVERSATION_STATES: frozenset[str] = frozenset(
    {
        "GREETING",
        "ASK_SERVICE",
        "ASK_DAY",
        "ASK_TIME",
        "ASK_PROFESSIONAL",
        "CONFIRM",
        "DONE",
        "HUMAN_HANDOFF",
    }
)


@dataclass
class Service:
    name: str
    price: int  # reais
    minutes: int = 40


@dataclass
class Professional:
    name: str
    services: list[str] = field(default_factory=list)  # nomes de serviços; vazio = todos
    is_active: bool = True


@dataclass
class Business:
    """Negócio (barbearia/salão) — o equivalente multi-tenant da ``Clinic`` do Amanda."""

    slug: str
    name: str
    address: str
    hours: str  # texto exibido ao cliente, ex: "seg a sáb, 9h às 20h"
    open_hour: int = 9
    close_hour: int = 20
    slot_minutes: int = 60
    owner_phone: str = ""
    whatsapp_phone: str = ""  # número do negócio (para resolver multi-tenant)
    whatsapp_provider: str = "evolution"
    services: list[Service] = field(default_factory=list)
    professionals: list[Professional] = field(default_factory=list)
    is_active: bool = True

    def service_by_name(self, name: str) -> Service | None:
        wanted = name.strip().lower()
        for service in self.services:
            if service.name.lower() == wanted:
                return service
        return None


@dataclass
class Customer:
    id: str = field(default_factory=new_id)
    business_slug: str = ""
    name: str | None = None
    phone_e164: str = ""


@dataclass
class ChatMessage:
    id: str = field(default_factory=new_id)
    business_slug: str = ""
    conversation_id: str = ""
    external_message_id: str | None = None
    role: str = "user"  # user | assistant | human_agent | system
    content: str = ""
    media_type: str = "text"
    created_at: datetime = field(default_factory=utc_now)


@dataclass
class Conversation:
    id: str = field(default_factory=new_id)
    business_slug: str = ""
    customer_id: str = ""
    customer_name: str | None = None
    customer_phone: str = ""
    current_state: str = "GREETING"
    confirmed_facts: dict = field(default_factory=dict)
    pending_fields: list[str] = field(default_factory=list)
    human_handoff_active: bool = False
    handoff_reason: str | None = None
    human_request_count: int = 0
    last_message_at: datetime = field(default_factory=utc_now)
    created_at: datetime = field(default_factory=utc_now)


@dataclass
class Appointment:
    id: str = field(default_factory=new_id)
    business_slug: str = ""
    customer_id: str = ""
    customer_phone: str = ""
    customer_name: str | None = None
    service: str = ""
    professional: str | None = None
    date: str = ""  # YYYY-MM-DD
    time: str = ""  # HH:MM
    start: datetime | None = None
    duration_minutes: int = 40
    status: str = "CONFIRMED"
    calendar_url: str | None = None
    created_at: datetime = field(default_factory=utc_now)


@dataclass
class FollowUpTask:
    """Lembrete — o equivalente ao ``FollowUpTask`` do Amanda."""

    id: str = field(default_factory=new_id)
    appointment_id: str = ""
    business_slug: str = ""
    customer_phone: str = ""
    kind: str = "D1"  # D1 = 1 dia antes | H2 = 2h antes
    message_template: str = ""
    scheduled_for: datetime = field(default_factory=utc_now)
    status: str = "PENDING"  # PENDING | SENT | FAILED | CANCELLED
    created_at: datetime = field(default_factory=utc_now)


@dataclass
class WaitlistEntry:
    id: str = field(default_factory=new_id)
    business_slug: str = ""
    customer_phone: str = ""
    service: str = ""
    preferred_period: str = "qualquer"  # manha | tarde | noite | qualquer
    status: str = "WAITING"  # WAITING | OFFERED | EXPIRED | CONVERTED
    offer_expires_at: datetime | None = None
    created_at: datetime = field(default_factory=utc_now)


class Store:
    """Armazenamento em memória com travas por slot (ver módulo docstring)."""

    def __init__(self) -> None:
        self.businesses: dict[str, Business] = {}
        self.customers: dict[str, Customer] = {}
        self.conversations: dict[str, Conversation] = {}
        self.messages: list[ChatMessage] = []
        self.appointments: dict[str, Appointment] = {}
        self.followups: dict[str, FollowUpTask] = {}
        self.waitlist: dict[str, WaitlistEntry] = {}
        self.seen_message_ids: set[str] = set()
        self._lock = asyncio.Lock()
        self._slot_locks: dict[str, asyncio.Lock] = {}

    def reset(self) -> None:
        self.__init__()

    def get_or_create_customer(
        self, business_slug: str, phone: str, name: str | None = None
    ) -> Customer:
        for customer in self.customers.values():
            if customer.business_slug == business_slug and customer.phone_e164 == phone:
                if name and not customer.name:
                    customer.name = name
                return customer
        customer = Customer(business_slug=business_slug, phone_e164=phone, name=name)
        self.customers[customer.id] = customer
        return customer

    def get_or_create_conversation(
        self, business_slug: str, customer: Customer
    ) -> Conversation:
        for conv in self.conversations.values():
            if conv.business_slug == business_slug and conv.customer_id == customer.id:
                return conv
        conv = Conversation(
            business_slug=business_slug,
            customer_id=customer.id,
            customer_phone=customer.phone_e164,
            customer_name=customer.name,
        )
        self.conversations[conv.id] = conv
        return conv

    def add_message(self, message: ChatMessage) -> None:
        self.messages.append(message)

    def is_duplicate(self, external_message_id: str | None) -> bool:
        if not external_message_id:
            return False
        if external_message_id in self.seen_message_ids:
            return True
        self.seen_message_ids.add(external_message_id)
        return False

    async def slot_lock(self, business_slug: str, date: str, time: str) -> asyncio.Lock:
        """Lock exclusivo por slot — serializa reservas concorrentes do mesmo horário."""
        key = f"{business_slug}|{date}|{time}"
        async with self._lock:
            if key not in self._slot_locks:
                self._slot_locks[key] = asyncio.Lock()
            return self._slot_locks[key]

    def is_slot_booked(self, business_slug: str, date: str, time: str) -> bool:
        return any(
            appt.business_slug == business_slug
            and appt.date == date
            and appt.time == time
            and appt.status == "CONFIRMED"
            for appt in self.appointments.values()
        )


STORE = Store()
