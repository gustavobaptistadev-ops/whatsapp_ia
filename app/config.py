"""Configuração por negócio — edite um item por cliente.

No ``ia_amanda_completo`` cada clínica era um tenant no banco (``Clinic``:
nome, telefone, provedor de WhatsApp). Aqui cada barbearia/salão é um
``Business`` em ``app/store.py``; este arquivo só traz os valores iniciais.

Para cadastrar um segundo negócio sem editar código, use o painel
``GET /panel`` (ver ``app/panel.py``) ou a API ``POST /api/v1/businesses``.
"""
from __future__ import annotations

from app.store import STORE, Business, Professional, Service

DEFAULT_BUSINESS = Business(
    slug="barbearia-teste-aguas-claras",
    name="Barbearia Teste Águas Claras",
    address="Águas Claras, Brasília — DF",
    hours="seg a sáb, 9h às 20h",
    open_hour=9,
    close_hour=20,
    slot_minutes=60,
    owner_phone="5561999612495",
    whatsapp_phone="5561999612495",
    whatsapp_provider="evolution",
    services=[
        # Média de teste para Águas Claras (04/12/2026, fontes: Ferreira Club
        # Corte R$ 55 / Barba R$ 55, Brasil Prime Corte R$ 40 / Barba R$ 40,
        # Barbearia Federal Corte R$ 50, Barbaria Corte R$ 40 / Barba R$ 30).
        Service(name="Corte", price=45, minutes=40),
        Service(name="Barba", price=40, minutes=30),
        Service(name="Corte + Barba", price=75, minutes=60),
        Service(name="Pezinho", price=25, minutes=15),
        Service(name="Sobrancelha", price=25, minutes=20),
        Service(name="Corte Infantil", price=35, minutes=40),
    ],
    professionals=[],
)

# Compatibilidade com o MVP inicial (um só negócio).
BUSINESS = {
    "name": DEFAULT_BUSINESS.name,
    "address": DEFAULT_BUSINESS.address,
    "hours": DEFAULT_BUSINESS.hours,
    "owner_phone": DEFAULT_BUSINESS.owner_phone,
    "services": [
        {"name": s.name, "price": s.price, "minutes": s.minutes}
        for s in DEFAULT_BUSINESS.services
    ],
}


def load_default_business() -> Business:
    """Registra o negócio de exemplo no store, se ainda não existir."""
    if DEFAULT_BUSINESS.slug not in STORE.businesses:
        STORE.businesses[DEFAULT_BUSINESS.slug] = DEFAULT_BUSINESS
        STORE.save_business(DEFAULT_BUSINESS)
    return STORE.businesses[DEFAULT_BUSINESS.slug]


def resolve_business(
    *, slug: str | None = None, display_phone: str | None = None
) -> Business | None:
    """Resolve o negócio (multi-tenant), na mesma ordem do Amanda.

    1. slug explícito (``?business=...``);
    2. número exibido no payload Meta (``display_phone_number``);
    3. primeiro negócio ativo cadastrado.
    """
    load_default_business()
    if slug:
        business = STORE.businesses.get(slug)
        if business is not None and business.is_active:
            return business
    if display_phone:
        digits = "".join(c for c in display_phone if c.isdigit())
        for business in STORE.businesses.values():
            if not business.is_active:
                continue
            phone_digits = "".join(c for c in business.whatsapp_phone if c.isdigit())
            if digits and (digits in phone_digits or phone_digits in digits):
                return business
    for business in STORE.businesses.values():
        if business.is_active:
            return business
    return None
