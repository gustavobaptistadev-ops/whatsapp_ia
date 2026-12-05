"""Painel do dono — agenda do dia, próximos horários e atenção ao cliente.

Evolução de experiência (ver ``docs/experiencia.md``): antes o painel só
listava negócios, conversas e agendamentos. Agora o dono vê, sem precisar
ficar no celular:
- agenda de hoje e próximos agendamentos, com contagem;
- conversas que precisam de atenção (handoff humano ativo);
- ações de 1 toque por agendamento: Concluir, Falta, Cancelar.

Sem login — NÃO expor na internet sem autenticação (ver
``docs/homologacao.md``, item 3). Em produção, colocar atrás de login.

Rotas:
- ``GET /panel`` — página HTML do painel.
- ``POST /api/v1/businesses`` — cadastra um negócio (JSON).
- ``GET /api/v1/businesses`` — lista negócios cadastrados.
- Ações de agendamento: ``POST /api/v1/agenda/appointments/{id}/complete``,
  ``.../no-show`` e ``.../cancel`` (ver ``app/agenda/router.py``).
- Retomar o bot: ``POST /api/v1/whatsapp/conversations/{id}/handoff``.
"""
from __future__ import annotations

import json
from datetime import UTC, date, datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from app.agenda.service import AgendaService
from app.config import load_default_business
from app.store import STORE, Business, Professional, Service

router = APIRouter(tags=["panel"])


class ServiceIn(BaseModel):
    name: str
    price: int = 40
    minutes: int = 40


class ProfessionalIn(BaseModel):
    name: str


class BusinessCreate(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    name: str
    address: str = ""
    hours: str = "seg a sáb, 9h às 20h"
    open_hour: int = 9
    close_hour: int = 20
    slot_minutes: int = 60
    owner_phone: str = ""
    whatsapp_phone: str = ""
    whatsapp_provider: str = "evolution"
    services: list[ServiceIn] = Field(default_factory=list)
    professionals: list[ProfessionalIn] = Field(default_factory=list)


class BusinessRead(BaseModel):
    slug: str
    name: str
    address: str
    hours: str
    owner_phone: str
    whatsapp_phone: str
    whatsapp_provider: str
    services: list[ServiceIn]
    professionals: list[ProfessionalIn]
    is_active: bool


def _to_read(business: Business) -> BusinessRead:
    return BusinessRead(
        slug=business.slug,
        name=business.name,
        address=business.address,
        hours=business.hours,
        owner_phone=business.owner_phone,
        whatsapp_phone=business.whatsapp_phone,
        whatsapp_provider=business.whatsapp_provider,
        services=[
            ServiceIn(name=s.name, price=s.price, minutes=s.minutes)
            for s in business.services
        ],
        professionals=[ProfessionalIn(name=p.name) for p in business.professionals],
        is_active=business.is_active,
    )


@router.get("/api/v1/businesses", response_model=list[BusinessRead])
async def list_businesses() -> list[BusinessRead]:
    load_default_business()
    return [_to_read(b) for b in STORE.businesses.values()]


@router.post("/api/v1/businesses", response_model=BusinessRead, status_code=201)
async def create_business(payload: BusinessCreate) -> BusinessRead:
    """Cadastra um segundo negócio (segundo WhatsApp) sem misturar agendas."""
    load_default_business()
    if payload.slug in STORE.businesses:
        raise HTTPException(status_code=409, detail="Já existe um negócio com esse slug.")
    business = Business(
        slug=payload.slug,
        name=payload.name,
        address=payload.address,
        hours=payload.hours,
        open_hour=payload.open_hour,
        close_hour=payload.close_hour,
        slot_minutes=payload.slot_minutes,
        owner_phone=payload.owner_phone,
        whatsapp_phone=payload.whatsapp_phone,
        whatsapp_provider=payload.whatsapp_provider,
        services=[
            Service(name=s.name, price=s.price, minutes=s.minutes)
            for s in payload.services
        ],
        professionals=[Professional(name=p.name) for p in payload.professionals],
    )
    STORE.businesses[business.slug] = business
    STORE.save_business(business)
    return _to_read(business)


def _action_buttons(appointment_id: str) -> str:
    return (
        f"<button onclick=\"act('{appointment_id}', 'complete')\">Concluir</button> "
        f"<button onclick=\"act('{appointment_id}', 'no-show')\">Falta</button> "
        f"<button onclick=\"act('{appointment_id}', 'cancel')\">Cancelar</button>"
    )


@router.get("/panel", response_class=HTMLResponse)
async def panel(request: Request) -> HTMLResponse:
    """Página do painel do dono — agenda de hoje, próximos e atenção."""
    default_business = load_default_business()
    today = datetime.now(UTC).date()
    all_statuses = frozenset({"CONFIRMED", "CANCELLED", "COMPLETED", "NO_SHOW"})

    today_rows = ""
    upcoming_rows = ""
    no_show_count = 0
    for business in STORE.businesses.values():
        today_appts = AgendaService.list_appointments(
            business.slug, today, statuses=all_statuses
        )
        for a in today_appts:
            if a.status == "NO_SHOW":
                no_show_count += 1
            actions = _action_buttons(a.id) if a.status == "CONFIRMED" else ""
            today_rows += (
                f"<tr><td>{a.time}</td><td>{a.customer_name or a.customer_phone}</td>"
                f"<td>{a.service}</td><td>{a.status}</td><td>{actions}</td></tr>"
            )
        upcoming = [
            a
            for a in AgendaService.list_appointments(
                business.slug, statuses=frozenset({"CONFIRMED"})
            )
            if a.date > today.isoformat()
        ][:20]
        for a in upcoming:
            upcoming_rows += (
                f"<tr><td>{a.date} {a.time}</td><td>{a.customer_name or a.customer_phone}</td>"
                f"<td>{a.service}</td><td>{a.status}</td>"
                f"<td>{_action_buttons(a.id)}</td></tr>"
            )

    handoffs = [
        c for c in STORE.conversations.values() if c.human_handoff_active
    ]
    handoff_rows = "".join(
        f"<tr><td>{c.customer_phone}</td><td>{c.handoff_reason or ''}</td>"
        f"<td>{c.current_state}</td>"
        f"<td><button onclick=\"resumeBot('{c.id}')\">Retomar bot</button></td></tr>"
        for c in sorted(handoffs, key=lambda c: c.last_message_at, reverse=True)
    )
    today_confirmed = sum(
        1
        for a in STORE.appointments.values()
        if a.date == today.isoformat() and a.status == "CONFIRMED"
    )
    upcoming_confirmed = sum(
        1
        for a in STORE.appointments.values()
        if a.date > today.isoformat() and a.status == "CONFIRMED"
    )

    business_rows = "".join(
        f"<tr><td>{b.slug}</td><td>{b.name}</td><td>{b.whatsapp_phone}</td>"
        f"<td>{b.whatsapp_provider}</td><td>{len(b.services)} serviços</td></tr>"
        for b in STORE.businesses.values()
    )
    # Serviços reais do negócio padrão para o formulário — antes o formulário
    # usava valores fixos de exemplo (Corte R$ 40 / Barba R$ 30) que não
    # batiam com o negócio cadastrado.
    default_services = json.dumps(
        [
            {"name": s.name, "price": s.price, "minutes": s.minutes}
            for s in default_business.services
        ]
    )
    html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="utf-8"><title>Painel — {default_business.name}</title></head>
<body>
<h1>Painel — {default_business.name}</h1>
<p>Hoje: <strong>{today_confirmed} confirmado(s)</strong> &middot;
Próximos: <strong>{upcoming_confirmed}</strong> &middot;
Precisam de atenção: <strong>{len(handoffs)}</strong> &middot;
Faltas hoje: <strong>{no_show_count}</strong></p>

<h2>Precisam de atenção</h2>
<table border="1"><tr><th>Cliente</th><th>Motivo</th><th>Estado</th><th>Ação</th></tr>
{handoff_rows or "<tr><td colspan='4'>Nenhuma conversa esperando o dono.</td></tr>"}</table>

<h2>Agenda de hoje — {today.strftime('%d/%m/%Y')}</h2>
<table border="1"><tr><th>Hora</th><th>Cliente</th><th>Serviço</th><th>Status</th><th>Ações</th></tr>
{today_rows or "<tr><td colspan='5'>Nenhum agendamento hoje.</td></tr>"}</table>

<h2>Próximos agendamentos</h2>
<table border="1"><tr><th>Quando</th><th>Cliente</th><th>Serviço</th><th>Status</th><th>Ações</th></tr>
{upcoming_rows or "<tr><td colspan='5'>Nenhum agendamento futuro.</td></tr>"}</table>

<h2>Negócios cadastrados</h2>
<table border="1"><tr><th>Slug</th><th>Nome</th><th>WhatsApp</th><th>Provedor</th><th>Serviços</th></tr>
{business_rows}</table>

<h2>Cadastrar segundo negócio</h2>
<form id="form">
<label>Slug: <input name="slug" value="barbearia-2" required></label><br>
<label>Nome: <input name="name" value="Barbearia 2" required></label><br>
<label>WhatsApp do negócio: <input name="whatsapp_phone" value="5561988888888"></label><br>
<label>Telefone do dono: <input name="owner_phone" value="5561988888888"></label><br>
<label>Provedor: <select name="whatsapp_provider"><option value="meta_cloud">Meta Cloud (oficial)</option><option value="evolution">Evolution</option></select></label><br>
<button type="submit">Cadastrar</button>
</form>
<p id="msg"></p>
<script>
const DEFAULT_SERVICES = {default_services};
async function act(id, action) {{
  const r = await fetch("/api/v1/agenda/appointments/" + id + "/" + action, {{method: "POST"}});
  if (r.ok) location.reload(); else alert("Erro: " + (await r.text()));
}}
async function resumeBot(id) {{
  const r = await fetch("/api/v1/whatsapp/conversations/" + id + "/handoff", {{method: "POST", headers: {{"Content-Type": "application/json"}}, body: JSON.stringify({{active: false, reason: "Dono retomou no painel"}})}});
  if (r.ok) location.reload(); else alert("Erro: " + (await r.text()));
}}
document.getElementById("form").addEventListener("submit", async (e) => {{
  e.preventDefault();
  const f = new FormData(e.target);
  const body = {{
    slug: f.get("slug"), name: f.get("name"),
    whatsapp_phone: f.get("whatsapp_phone"), owner_phone: f.get("owner_phone"),
    whatsapp_provider: f.get("whatsapp_provider"),
    services: DEFAULT_SERVICES,
    professionals: []
  }};
  const r = await fetch("/api/v1/businesses", {{method: "POST", headers: {{"Content-Type": "application/json"}}, body: JSON.stringify(body)}});
  document.getElementById("msg").textContent = r.ok ? "Negócio cadastrado! Recarregue a página." : "Erro: " + (await r.text());
}});
</script>
<p>A API também aceita JSON direto em <code>POST /api/v1/businesses</code> com
<code>slug</code>, <code>name</code>, <code>whatsapp_phone</code>,
<code>owner_phone</code>, <code>services</code> e <code>professionals</code>.</p>
</body>
</html>"""
    return HTMLResponse(content=html)
