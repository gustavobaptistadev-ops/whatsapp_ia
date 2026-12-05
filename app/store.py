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

Item 1 da evolução (05/12/2026): com ``DATABASE_URL`` definido, ``STORE``
é um ``PostgresStore`` (``app/db/postgres_store.py``) — mesma interface,
com write-through para o Postgres e carga do banco na subida. Sem
``DATABASE_URL``, continua este store em memória.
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
    misunderstood_count: int = 0  # mensagens seguidas sem entender; 2x -> handoff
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

    backend = "memory"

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
        # Reinicializa os campos diretamente (em vez de chamar __init__),
        # para as subclasses com __init__ diferente — como o PostgresStore,
        # que precisa do DSN — continuarem funcionando.
        self.businesses = {}
        self.customers = {}
        self.conversations = {}
        self.messages = []
        self.appointments = {}
        self.followups = {}
        self.waitlist = {}
        self.seen_message_ids = set()
        self._lock = asyncio.Lock()
        self._slot_locks = {}

    # -- persistência ------------------------------------------------------
    # No store em memória, estes métodos não fazem nada: os dados já estão
    # nas estruturas acima. No PostgresStore (app/db/postgres_store.py) eles
    # gravam no banco na hora (write-through). O resto do código chama
    # ``save_*`` depois de criar ou mudar um registro, sem precisar saber
    # qual backend está ativo.
    def save_business(self, business: Business) -> None:
        return None

    def save_customer(self, customer: Customer) -> None:
        return None

    def save_conversation(self, conversation: Conversation) -> None:
        return None

    def save_message(self, message: ChatMessage) -> None:
        return None

    def save_appointment(self, appointment: Appointment) -> None:
        return None

    def save_followup(self, task: FollowUpTask) -> None:
        return None

    def save_waitlist(self, entry: WaitlistEntry) -> None:
        return None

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


def _build_store() -> Store:
    """Escolhe o backend na importação do módulo.

    Com ``DATABASE_URL`` definido (no ambiente ou no ``.env``), o store é
    o Postgres — os dados sobrevivem a reinício. Sem ele, é o store em
    memória (comportamento atual; é assim que os testes rodam sem banco).
    A decisão acontece aqui, uma só vez, para que todos os módulos que
    fazem ``from app.store import STORE`` recebam o mesmo objeto.
    """
    import os

    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:  # python-dotenv é dependência, mas não travar sem ele
        pass
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        return Store()
    from app.db.postgres_store import PostgresStore

    return PostgresStore(dsn)


_STORE: Store | None = None


def __getattr__(name: str) -> Store:
    """Resolve ``STORE`` na primeira vez que alguém o importa.

    Preguiçoso de propósito: construir o store na importação do módulo
    criava um ciclo (``app.store`` -> ``app.db.postgres_store`` ->
    ``app.store``) e quebrava ``python -m app.db.migrate``. Assim, o
    backend só é escolhido quando o primeiro módulo acessa ``STORE`` —
    e todos recebem o mesmo objeto, guardado em ``_STORE``.
    """
    if name == "STORE":
        global _STORE
        if _STORE is None:
            _STORE = _build_store()
        return _STORE
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
