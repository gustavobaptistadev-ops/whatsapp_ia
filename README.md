# Automação de WhatsApp — Barbearias e Salões (Brasília)

Responde preço e horários, agenda o horário e lembra o cliente um dia antes e 2h antes.
Para barbearias e salões em Águas Claras, Taguatinga e Guará.

## Origem

Reaproveitamento do repositório privado `ia_amanda_completo` (Gustavo):
triagem clínica, agendamento e atendimento via WhatsApp com Evolution API,
botões interativos, roteamento multi-tenant e RAG com Gemini. Ver o que foi
copiado, adaptado e deixado de fora em `docs/adaptacao.md`.

## O que a automação faz (MVP)

1. Responde "qual o preço?", "quais horários?" e "onde fica?" em menos de 5 segundos
2. Agenda: cliente escolhe serviço, dia e hora — cai no Google Agenda do dono (link)
3. Lembrete automático 1 dia antes e 2h antes, para diminuir falta
4. Se não entender, passa para o dono no WhatsApp
5. Multi-tenant: cada negócio tem seu número, seus serviços e sua agenda

## Estrutura

```
app/
  main.py              # FastAPI: webhook + agenda + painel
  settings.py          # Config via .env (WhatsApp Meta/Evolution)
  config.py            # Negócios, serviços e preços (multi-tenant)
  store.py             # Dados: em memória, ou Postgres com DATABASE_URL (ver docs/postgres.md)
  db/                  # Postgres: schema.sql, PostgresStore, migrate.py
  observability.py     # Logs com mascaramento de telefone
  panel.py             # Painel /panel: cadastrar 2º negócio, ver conversas e agenda
  booking.py           # Compat: book_slot / list_free_slots
  reminders.py         # Compat: reminders_due / reminder_text
  whatsapp/
    client.py          # Cliente Meta Cloud + Evolution (portado do Amanda)
    router.py          # Webhook: assinatura, debounce, rate limit, dedupe
    flow.py            # Fluxo barbearia: serviço -> dia -> hora -> confirmação
    rate_limiter.py    # Rate limit por telefone (portado do Amanda)
    lock_manager.py    # Lock por telefone (portado do Amanda)
    models.py          # Conversation / ChatMessage (reexporta store)
    schemas.py         # Pydantic (portado do Amanda)
  agenda/
    service.py         # Slots, reserva com trava, cancelamento (portado do Amanda)
    calendar.py        # Link Google Agenda + ICS com alarmes 24h/2h (portado)
    waitlist.py        # Lista de espera (portado do Amanda)
    router.py          # API REST: /slots, /book, /cancel, /appointments
  followup/
    worker.py          # Worker de lembretes D-1 e 2h (portado do Amanda)
tests/
  test_whatsapp_webhook.py   # 8 testes (webhook, fluxo, conflito, multi-tenant, painel)
docs/
  adaptacao.md         # O que veio do Amanda, o que ficou de fora e por quê
  homologacao.md       # Checklist de homologação e parecer de produção
```

## Rodar local

```bash
cp .env.example .env
# preencha WHATSAPP_PROVIDER, WHATSAPP_VERIFY_TOKEN e as credenciais
# Meta Cloud (recomendado) ou Evolution API v2.3.8
pip install -r requirements.txt
uvicorn app.main:app --reload
# Painel: http://localhost:8000/panel
# Testes: pytest tests/ -q
```

## Preço sugerido

- Implantação: R$ 490 a R$ 990, só uma vez
- Mensalidade: R$ 197 a R$ 297 por mês
- Primeiro cliente: 7 dias de teste grátis

## Meta

- 1 cliente em teste em dezembro
- 2 clientes pagando em janeiro
- Com 2 clientes a R$ 247/mês, são R$ 494/mês de renda que não depende de hora rodada

## Status

Homologação em andamento — ver `docs/homologacao.md` para o checklist e o parecer.
