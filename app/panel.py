"""Painel simples para cadastrar e ver os negócios (multi-tenant).

O Amanda tinha um painel web em Next.js (``apps/web``) para clínicas, com
login JWT — pesado demais para o MVP e acoplado a auth/LGPD. O Mantto tinha
uma página de CRM de WhatsApp (``apps/web/src/app/whatsapp-crm``), também em
Next.js. Nenhum dos dois foi reaproveitado: aqui o painel é uma página HTML
simples servida pelo próprio FastAPI, sem login — suficiente para o teste
de homologação com 2 negócios. Em produção, colocar atrás de login
(ver ``docs/homologacao.md``).

Rotas:
- ``GET /panel`` — página HTML: lista negócios, conversas e agendamentos,
  e formulário para cadastrar um segundo negócio com seu número de WhatsApp.
- ``POST /api/v1/businesses`` — cadastra um negócio (JSON).
- ``GET /api/v1/businesses`` — lista negócios cadastrados.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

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
    return _to_read(business)


@router.get("/panel", response_class=HTMLResponse)
async def panel(request: Request) -> HTMLResponse:
    """Página do painel — lista negócios, conversas e agendamentos."""
    load_default_business()
    business_rows = "".join(
        f"<tr><td>{b.slug}</td><td>{b.name}</td><td>{b.whatsapp_phone}</td>"
        f"<td>{b.whatsapp_provider}</td><td>{len(b.services)} serviços</td></tr>"
        for b in STORE.businesses.values()
    )
    conversation_rows = "".join(
        f"<tr><td>{c.business_slug}</td><td>{c.customer_phone}</td>"
        f"<td>{c.current_state}</td><td>{'sim' if c.human_handoff_active else 'não'}</td></tr>"
        for c in sorted(
            STORE.conversations.values(), key=lambda c: c.last_message_at, reverse=True
        )[:20]
    )
    appointment_rows = "".join(
        f"<tr><td>{a.business_slug}</td><td>{a.customer_name or ''}</td>"
        f"<td>{a.service}</td><td>{a.date} {a.time}</td><td>{a.status}</td></tr>"
        for a in sorted(
            STORE.appointments.values(), key=lambda a: (a.date, a.time)
        )[:20]
    )
    html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head><meta charset="utf-8"><title>Painel — Automação WhatsApp Barbearias</title></head>
<body>
<h1>Painel — Automação WhatsApp Barbearias</h1>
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
document.getElementById("form").addEventListener("submit", async (e) => {{
  e.preventDefault();
  const f = new FormData(e.target);
  const body = {{
    slug: f.get("slug"), name: f.get("name"),
    whatsapp_phone: f.get("whatsapp_phone"), owner_phone: f.get("owner_phone"),
    whatsapp_provider: f.get("whatsapp_provider"),
    services: [{{name: "Corte", price: 40, minutes: 40}}, {{name: "Barba", price: 30, minutes: 30}}],
    professionals: []
  }};
  const r = await fetch("/api/v1/businesses", {{method: "POST", headers: {{"Content-Type": "application/json"}}, body: JSON.stringify(body)}});
  document.getElementById("msg").textContent = r.ok ? "Negócio cadastrado! Recarregue a página." : "Erro: " + (await r.text());
}});
</script>
<p>A API também aceita JSON direto em <code>POST /api/v1/businesses</code> com
<code>slug</code>, <code>name</code>, <code>whatsapp_phone</code>,
<code>owner_phone</code>, <code>services</code> e <code>professionals</code>.</p>
<h2>Conversas recentes</h2>
<table border="1"><tr><th>Negócio</th><th>Cliente</th><th>Estado</th><th>Handoff</th></tr>
{conversation_rows or "<tr><td colspan='4'>Nenhuma conversa ainda.</td></tr>"}</table>
<h2>Agendamentos</h2>
<table border="1"><tr><th>Negócio</th><th>Cliente</th><th>Serviço</th><th>Quando</th><th>Status</th></tr>
{appointment_rows or "<tr><td colspan='5'>Nenhum agendamento ainda.</td></tr>"}</table>
</body>
</html>"""
    return HTMLResponse(content=html)
