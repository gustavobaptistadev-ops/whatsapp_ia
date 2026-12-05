"""Persistência em Postgres — Item 1 da evolução (05/12/2026).

Como funciona, sem reescrever o resto do código:

- ``PostgresStore`` herda de ``app.store.Store`` e mantém as mesmas
  estruturas em memória (``businesses``, ``customers``, ``conversations``,
  ``messages``, ``appointments``, ``followups``, ``waitlist``). O resto do
  código continua lendo e escrevendo nelas do mesmo jeito — nada muda no
  fluxo do WhatsApp, na agenda ou no painel.
- A diferença é o *write-through*: cada criação ou mudança é gravada no
  Postgres na hora (``save_business`` / ``save_customer`` /
  ``save_conversation`` / ``save_message`` / ``save_appointment`` /
  ``save_followup`` / ``save_waitlist``). No ``Store`` em memória esses
  métodos não fazem nada; aqui eles fazem o upsert.
- Na subida, o store lê tudo do Postgres de volta para a memória
  (``_load_all``). Reiniciar a aplicação — ou o servidor — não apaga mais
  conversas, agendamentos nem lembretes.
- A trava anti-conflito de verdade é o índice único parcial em
  ``appointments`` (ver ``app/db/schema.sql``): nenhum segundo agendamento
  CONFIRMED no mesmo negócio, dia e hora, nem entre dois processos ao
  mesmo tempo. Se o banco recusar, ``save_appointment`` vira o mesmo
  ``ValueError("Horário já ocupado...")`` que o fluxo já conhece.

Ativação: basta definir ``DATABASE_URL`` no ``.env``
(``postgresql://usuario:senha@host:5432/banco``). Sem ela, a aplicação
continua com o store em memória — é assim que os testes atuais rodam.
O esquema é criado sozinho na primeira conexão (DDL idempotente).

Limites conhecidos (piloto, 1 barbearia):
- as mensagens são carregadas todas na memória na subida; com muitos
  meses de histórico, convém arquivar as antigas — não é problema agora.
- um só processo (uvicorn) por vez: o lock por slot em memória só vale
  dentro do processo; entre processos, a garantia é o índice único.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import psycopg
from psycopg import errors as pg_errors
from psycopg.types.json import Jsonb

from app.store import (
    Appointment,
    Business,
    ChatMessage,
    Conversation,
    Customer,
    FollowUpTask,
    Professional,
    Service,
    Store,
    WaitlistEntry,
)

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = "1"


def _dt(value):
    """Normaliza datetime vindo do banco (sempre aware em UTC aqui)."""
    return value


class PostgresStore(Store):
    """Store com write-through para Postgres, mesma interface do em memória."""

    backend = "postgres"

    def __init__(self, dsn: str) -> None:
        super().__init__()
        self.dsn = dsn
        self._db_lock = threading.Lock()
        self._conn = psycopg.connect(dsn, autocommit=True)
        self._apply_schema()
        self._load_all()

    # -- conexão ---------------------------------------------------------
    def _exec(self, sql: str, params: tuple = ()):
        """Executa SQL com trava (a conexão é síncrona e compartilhada)."""
        with self._db_lock:
            with self._conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall() if cur.description else []

    def _apply_schema(self) -> None:
        with self._db_lock:
            with self._conn.cursor() as cur:
                cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001 — fechar não pode quebrar o desligamento
            pass

    # -- carga inicial ---------------------------------------------------
    def _load_all(self) -> None:
        for row in self._exec(
            "SELECT slug, name, address, hours, open_hour, close_hour,"
            " slot_minutes, owner_phone, whatsapp_phone, whatsapp_provider,"
            " services, professionals, is_active FROM businesses"
        ):
            (slug, name, address, hours, open_hour, close_hour, slot_minutes,
             owner_phone, whatsapp_phone, whatsapp_provider, services,
             professionals, is_active) = row
            self.businesses[slug] = Business(
                slug=slug, name=name, address=address, hours=hours,
                open_hour=open_hour, close_hour=close_hour,
                slot_minutes=slot_minutes, owner_phone=owner_phone,
                whatsapp_phone=whatsapp_phone, whatsapp_provider=whatsapp_provider,
                services=[Service(**s) for s in (services or [])],
                professionals=[Professional(**p) for p in (professionals or [])],
                is_active=is_active,
            )
        for row in self._exec(
            "SELECT id, business_slug, name, phone_e164 FROM customers"
        ):
            cid, slug, name, phone = row
            self.customers[cid] = Customer(
                id=cid, business_slug=slug, name=name, phone_e164=phone)
        for row in self._exec(
            "SELECT id, business_slug, customer_id, customer_name, customer_phone,"
            " current_state, confirmed_facts, pending_fields, human_handoff_active,"
            " handoff_reason, human_request_count, misunderstood_count,"
            " last_message_at, created_at FROM conversations"
        ):
            (cid, slug, customer_id, customer_name, customer_phone, state,
             facts, pending, handoff, reason, req_count, mis_count,
             last_at, created_at) = row
            self.conversations[cid] = Conversation(
                id=cid, business_slug=slug, customer_id=customer_id,
                customer_name=customer_name, customer_phone=customer_phone,
                current_state=state, confirmed_facts=facts or {},
                pending_fields=pending or [], human_handoff_active=handoff,
                handoff_reason=reason, human_request_count=req_count,
                misunderstood_count=mis_count, last_message_at=_dt(last_at),
                created_at=_dt(created_at),
            )
        for row in self._exec(
            "SELECT id, business_slug, conversation_id, external_message_id, role,"
            " content, media_type, created_at FROM messages ORDER BY created_at"
        ):
            (mid, slug, conv_id, ext_id, role, content, media_type, created_at) = row
            self.messages.append(ChatMessage(
                id=mid, business_slug=slug, conversation_id=conv_id,
                external_message_id=ext_id, role=role, content=content,
                media_type=media_type, created_at=_dt(created_at),
            ))
        for row in self._exec(
            "SELECT id, business_slug, customer_id, customer_phone, customer_name,"
            " service, professional, date, time, start, duration_minutes, status,"
            " calendar_url, created_at FROM appointments"
        ):
            (aid, slug, customer_id, phone, name, service, professional, date,
             time, start, duration, status, calendar_url, created_at) = row
            self.appointments[aid] = Appointment(
                id=aid, business_slug=slug, customer_id=customer_id,
                customer_phone=phone, customer_name=name, service=service,
                professional=professional, date=date, time=time,
                start=_dt(start) if start else None, duration_minutes=duration,
                status=status, calendar_url=calendar_url,
                created_at=_dt(created_at),
            )
        for row in self._exec(
            "SELECT id, appointment_id, business_slug, customer_phone, kind,"
            " message_template, scheduled_for, status, created_at FROM followups"
        ):
            (fid, appt_id, slug, phone, kind, template, scheduled_for, status,
             created_at) = row
            self.followups[fid] = FollowUpTask(
                id=fid, appointment_id=appt_id, business_slug=slug,
                customer_phone=phone, kind=kind, message_template=template,
                scheduled_for=_dt(scheduled_for), status=status,
                created_at=_dt(created_at),
            )
        for row in self._exec(
            "SELECT id, business_slug, customer_phone, service, preferred_period,"
            " status, offer_expires_at, created_at FROM waitlist"
        ):
            (wid, slug, phone, service, period, status, expires, created_at) = row
            self.waitlist[wid] = WaitlistEntry(
                id=wid, business_slug=slug, customer_phone=phone, service=service,
                preferred_period=period, status=status,
                offer_expires_at=_dt(expires) if expires else None,
                created_at=_dt(created_at),
            )
        for (ext_id,) in self._exec("SELECT external_message_id FROM seen_message_ids"):
            self.seen_message_ids.add(ext_id)

    # -- persistência (write-through) ------------------------------------
    def save_business(self, business: Business) -> None:
        self._exec(
            "INSERT INTO businesses (slug, name, address, hours, open_hour,"
            " close_hour, slot_minutes, owner_phone, whatsapp_phone,"
            " whatsapp_provider, services, professionals, is_active)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name,"
            " address = EXCLUDED.address, hours = EXCLUDED.hours,"
            " open_hour = EXCLUDED.open_hour, close_hour = EXCLUDED.close_hour,"
            " slot_minutes = EXCLUDED.slot_minutes,"
            " owner_phone = EXCLUDED.owner_phone,"
            " whatsapp_phone = EXCLUDED.whatsapp_phone,"
            " whatsapp_provider = EXCLUDED.whatsapp_provider,"
            " services = EXCLUDED.services,"
            " professionals = EXCLUDED.professionals,"
            " is_active = EXCLUDED.is_active",
            (
                business.slug, business.name, business.address, business.hours,
                business.open_hour, business.close_hour, business.slot_minutes,
                business.owner_phone, business.whatsapp_phone,
                business.whatsapp_provider,
                Jsonb([{"name": s.name, "price": s.price, "minutes": s.minutes}
                       for s in business.services]),
                Jsonb([{"name": p.name,
                        "services": list(p.services),
                        "is_active": p.is_active}
                       for p in business.professionals]),
                business.is_active,
            ),
        )

    def save_customer(self, customer: Customer) -> None:
        self._exec(
            "INSERT INTO customers (id, business_slug, name, phone_e164)"
            " VALUES (%s, %s, %s, %s)"
            " ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name,"
            " phone_e164 = EXCLUDED.phone_e164",
            (customer.id, customer.business_slug, customer.name, customer.phone_e164),
        )

    def save_conversation(self, conversation: Conversation) -> None:
        self._exec(
            "INSERT INTO conversations (id, business_slug, customer_id,"
            " customer_name, customer_phone, current_state, confirmed_facts,"
            " pending_fields, human_handoff_active, handoff_reason,"
            " human_request_count, misunderstood_count, last_message_at, created_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (id) DO UPDATE SET customer_name = EXCLUDED.customer_name,"
            " customer_phone = EXCLUDED.customer_phone,"
            " current_state = EXCLUDED.current_state,"
            " confirmed_facts = EXCLUDED.confirmed_facts,"
            " pending_fields = EXCLUDED.pending_fields,"
            " human_handoff_active = EXCLUDED.human_handoff_active,"
            " handoff_reason = EXCLUDED.handoff_reason,"
            " human_request_count = EXCLUDED.human_request_count,"
            " misunderstood_count = EXCLUDED.misunderstood_count,"
            " last_message_at = EXCLUDED.last_message_at",
            (
                conversation.id, conversation.business_slug, conversation.customer_id,
                conversation.customer_name, conversation.customer_phone,
                conversation.current_state, Jsonb(dict(conversation.confirmed_facts or {})),
                Jsonb(list(conversation.pending_fields or [])),
                conversation.human_handoff_active, conversation.handoff_reason,
                conversation.human_request_count, conversation.misunderstood_count,
                conversation.last_message_at, conversation.created_at,
            ),
        )

    def save_message(self, message: ChatMessage) -> None:
        self._exec(
            "INSERT INTO messages (id, business_slug, conversation_id,"
            " external_message_id, role, content, media_type, created_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (id) DO NOTHING",
            (
                message.id, message.business_slug, message.conversation_id,
                message.external_message_id, message.role, message.content,
                message.media_type, message.created_at,
            ),
        )

    def save_appointment(self, appointment: Appointment) -> None:
        try:
            self._exec(
                "INSERT INTO appointments (id, business_slug, customer_id,"
                " customer_phone, customer_name, service, professional, date, time,"
                " start, duration_minutes, status, calendar_url, created_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " ON CONFLICT (id) DO UPDATE SET customer_id = EXCLUDED.customer_id,"
                " customer_phone = EXCLUDED.customer_phone,"
                " customer_name = EXCLUDED.customer_name,"
                " service = EXCLUDED.service, professional = EXCLUDED.professional,"
                " date = EXCLUDED.date, time = EXCLUDED.time, start = EXCLUDED.start,"
                " duration_minutes = EXCLUDED.duration_minutes,"
                " status = EXCLUDED.status, calendar_url = EXCLUDED.calendar_url",
                (
                    appointment.id, appointment.business_slug, appointment.customer_id,
                    appointment.customer_phone, appointment.customer_name,
                    appointment.service, appointment.professional, appointment.date,
                    appointment.time, appointment.start, appointment.duration_minutes,
                    appointment.status, appointment.calendar_url, appointment.created_at,
                ),
            )
        except pg_errors.UniqueViolation as exc:
            # Índice único parcial (business, date, time) WHERE CONFIRMED.
            raise ValueError("Horário já ocupado, escolha outro.") from exc

    def save_followup(self, task: FollowUpTask) -> None:
        self._exec(
            "INSERT INTO followups (id, appointment_id, business_slug,"
            " customer_phone, kind, message_template, scheduled_for, status, created_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status,"
            " scheduled_for = EXCLUDED.scheduled_for,"
            " message_template = EXCLUDED.message_template",
            (
                task.id, task.appointment_id, task.business_slug, task.customer_phone,
                task.kind, task.message_template, task.scheduled_for, task.status,
                task.created_at,
            ),
        )

    def save_waitlist(self, entry: WaitlistEntry) -> None:
        self._exec(
            "INSERT INTO waitlist (id, business_slug, customer_phone, service,"
            " preferred_period, status, offer_expires_at, created_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status,"
            " offer_expires_at = EXCLUDED.offer_expires_at,"
            " preferred_period = EXCLUDED.preferred_period",
            (
                entry.id, entry.business_slug, entry.customer_phone, entry.service,
                entry.preferred_period, entry.status, entry.offer_expires_at,
                entry.created_at,
            ),
        )

    # -- métodos do Store que também persistem -----------------------------
    def get_or_create_customer(self, business_slug: str, phone: str,
                               name: str | None = None) -> Customer:
        customer = super().get_or_create_customer(business_slug, phone, name)
        self.save_customer(customer)
        return customer

    def get_or_create_conversation(self, business_slug: str,
                                   customer: Customer) -> Conversation:
        conversation = super().get_or_create_conversation(business_slug, customer)
        self.save_conversation(conversation)
        return conversation

    def add_message(self, message: ChatMessage) -> None:
        super().add_message(message)
        self.save_message(message)
        if message.external_message_id:
            self.seen_message_ids.add(message.external_message_id)
            self._exec(
                "INSERT INTO seen_message_ids (external_message_id) VALUES (%s)"
                " ON CONFLICT (external_message_id) DO NOTHING",
                (message.external_message_id,),
            )

    def is_duplicate(self, external_message_id: str | None) -> bool:
        duplicate = super().is_duplicate(external_message_id)
        if not duplicate and external_message_id:
            self._exec(
                "INSERT INTO seen_message_ids (external_message_id) VALUES (%s)"
                " ON CONFLICT (external_message_id) DO NOTHING",
                (external_message_id,),
            )
        return duplicate

    def reset(self) -> None:
        """Limpa o banco e a memória — usado só em testes."""
        with self._db_lock:
            with self._conn.cursor() as cur:
                cur.execute(
                    "TRUNCATE messages, followups, waitlist, appointments,"
                    " conversations, customers, businesses, seen_message_ids"
                    " RESTART IDENTITY CASCADE"
                )
        super().reset()
