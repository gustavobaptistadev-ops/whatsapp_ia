# Adaptação do ia_amanda_completo

Fonte: `gustavobaptistadev-ops/ia_amanda_completo` (privado, último commit 27/11/2026).
Destino: `gustavobaptistadev-ops/whatsapp_ia` (branch `main`).

## Copiado fielmente (só mudaram os imports)

| Arquivo no Amanda | Arquivo aqui | O que é |
|---|---|---|
| `apps/api/amanda_api/modules/whatsapp/client.py` | `app/whatsapp/client.py` | Cliente híbrido Meta Cloud + Evolution: envio de texto em blocos, botões interativos, indicador de digitação, validação anti-SSRF de mídia, download de mídia |
| `apps/api/amanda_api/modules/whatsapp/rate_limiter.py` | `app/whatsapp/rate_limiter.py` | Rate limiter em janela deslizante por telefone (25 req/min) |
| `apps/api/amanda_api/modules/whatsapp/lock_manager.py` | `app/whatsapp/lock_manager.py` | Lock assíncrono por telefone (serializa rajadas do mesmo contato) |
| `apps/api/amanda_api/modules/agenda/calendar.py` | `app/agenda/calendar.py` | Link Google Agenda + ICS com alarmes 24h e 2h antes |

## Copiado e adaptado

| Arquivo no Amanda | Arquivo aqui | Adaptação |
|---|---|---|
| `apps/api/amanda_api/modules/whatsapp/router.py` (716 linhas) | `app/whatsapp/router.py` | Mantidos: verificação de assinatura Meta/Evolution fail-closed, extração Meta + Evolution + payload simples, verificação GET, debounce de rajadas, rate limit, lock por telefone, deduplicação, handoff, envio manual. Trocados: `Clinic`/`Patient`/SQLAlchemy/LGPD/auth por `Business`/`Customer`/store em memória; o orquestrador virou `app/whatsapp/flow.py` |
| `apps/api/amanda_api/modules/whatsapp/schemas.py` | `app/whatsapp/schemas.py` | Mesmos modelos; `clinic_id`/`patient_*` -> `business_slug`/`customer_*`; UUID -> str |
| `apps/api/amanda_api/modules/whatsapp/models.py` | `app/whatsapp/models.py` | SQLAlchemy -> dataclasses em `app/store.py` (reexportadas aqui) |
| `apps/api/amanda_api/config.py` | `app/settings.py` | Mantidos: WhatsApp híbrido e modo de ambiente. Removidos: Supabase, JWT, Gemini, LGPD/CFM. **Atualizado: Graph API v21.0 -> v27.0** (a v21.0 é aposentada em 21/01/2027) e provedor padrão `meta_cloud` |
| `apps/api/amanda_api/observability.py` | `app/observability.py` | Mantidos: `log_event` com mascaramento de telefone e `dispatch_operational_alert`. Removidos: Prometheus e mascaramento clínico (CPF, sintomas) |
| `apps/api/amanda_api/modules/agenda/service.py` | `app/agenda/service.py` | Mantidos: busca de slots exatos + alternativa mais próxima, reserva anti-conflito, cancelamento, `infer_period`. Trocados: SQLAlchemy/`TimeSlot`/`Doctor` por store em memória; `specialty` -> `service`; `doctor` -> `professional` (barbeiro) |
| `apps/api/amanda_api/modules/agenda/waitlist_service.py` | `app/agenda/waitlist.py` | Mantidos: deduplicação, oferta do slot liberado, expiração de ofertas. Trocados: SQLAlchemy por store em memória |
| `apps/api/amanda_api/modules/followup/worker.py` | `app/followup/worker.py` | Mantidos: ciclo único (limite 25), envio via `WhatsAppClient`, SENT/FAILED, loop com `asyncio.Event`. Trocados: SQLAlchemy por store em memória; `schedule_reminders` cria D-1 e 2h |
| `apps/api/tests/test_whatsapp_webhook.py` | `tests/test_whatsapp_webhook.py` | Mantidos: verificação GET do webhook e payload Meta. Sem DB/auth/Gemini |

## Criado do zero (não existia no Amanda para este nicho)

- `app/whatsapp/flow.py` — fluxo determinístico da barbearia (serviço -> dia -> hora -> confirmação), com botões, fuzzy matching de serviços e handoff. Substitui o `AmandaOrchestrator` (1.373 linhas, Gemini + RAG clínico).
- `app/store.py` — dados em memória com as mesmas entidades do Amanda (`Conversation`, `ChatMessage`, `Appointment`, `FollowUpTask`, `WaitlistEntry`) e trava por slot (equivalente em memória do `with_for_update()`).
- `app/config.py` — negócios multi-tenant com serviços, preços, horários e profissionais.
- `app/panel.py` — painel `/panel` + API `POST /api/v1/businesses` para cadastrar o segundo negócio. O painel do Amanda era Next.js com login JWT; o do Mantto era uma página de CRM em Next.js — nenhum dos dois foi reaproveitado (pesados demais para o MVP).
- `app/agenda/router.py` — API REST da agenda (`/slots`, `/book`, `/cancel`, `/appointments`).

## Deixado de fora — e por quê

- **Orquestrador com Gemini + RAG (`ai_engine/`)** — 1.373 linhas, triagem clínica, SOAP, segurança clínica e pgvector. Não serve para barbearia; o fluxo determinístico cobre preço, horários e agendamento sem custo de LLM e sem alucinação.
- **Triagem, pré-consulta/SOAP, pacientes, LGPD/CFM** (`triage/`, `preconsultation/`, `patients/`, `lgpd/`, `knowledge/`) — específicos de saúde; fora do escopo.
- **Auth JWT + RBAC (`auth/`)** — o painel do MVP não tem login (ver `docs/homologacao.md`: colocar atrás de login antes de expor na internet).
- **PostgreSQL/Supabase + Alembic + `database.py`/`db_base.py`** — o MVP usa store em memória. Para produção com mais de um processo, migrar para Postgres com `with_for_update(skip_locked=True)` — a semântica já está isolada em `app/store.py`.
- **Painel web Next.js (`apps/web`)** — substituído pelo painel simples em `app/panel.py`.
- **Download de mídia Meta no webhook (áudio/imagem)** — o router do Amanda baixava mídia do Graph para transcrição/visão. No MVP, áudio/imagem recebidos viram texto placeholder (`[Áudio recebido]`); transcrição é trabalho futuro, não bloqueia o MVP.
- **Dashboard e relatórios CSV** — fora do MVP; o painel mostra conversas e agendamentos.

## O que falta configurar (antes do primeiro cliente)

1. **WhatsApp** — escolher o provedor: Meta Cloud API (recomendado, oficial) ou Evolution API **v2.3.8** (não usar 2.4.0-rc nem `:latest`). Preencher `.env` a partir de `.env.example`.
2. **Webhook** — apontar a URL pública do servidor no Meta/Evolution; o endpoint é `POST /api/v1/whatsapp/webhook` e a verificação é `GET` com `hub.verify_token`.
3. **Google Agenda do dono** — hoje o agendamento gera link de 1 clique para o cliente adicionar no próprio Google Agenda; a escrita automática na agenda do dono é o próximo passo (ver `docs/homologacao.md`).
4. **Persistência** — o store em memória perde tudo se o servidor reiniciar. Para o teste de 7 dias está OK; para produção, migrar para banco.
