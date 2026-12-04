# Homologação — Automação WhatsApp Barbearias

Data da verificação: 04/12/2026. Ambiente de teste: Python 3.12.3, venv local,
sem credenciais reais de WhatsApp (envio em modo `dry_run`).

## 1. O código está moderno? (verificação de versões)

| Item | No Amanda (origem) | Aqui (MVP) | Situação em 04/12/2026 |
|---|---|---|---|
| Python | — | 3.12.3 | Atual. 3.12 é suportado; 3.13/3.14 existem, sem necessidade de migrar agora. O código usa `datetime.UTC` (3.11+). |
| FastAPI | `>=0.115.0` | 0.165.1 instalado | Atual. **Atenção:** a telemetria do FastAPI 0.165 é incompatível com `opentelemetry-api >= 1.44` (`get_logger()` muda de assinatura e quebra o servidor/TestClient). Fixado `opentelemetry-api>=1.37.0,<1.44` no `requirements.txt`. |
| httpx / pydantic / pydantic-settings / uvicorn / icalendar / pytest | `httpx>=0.27`, `pydantic>=2.7` | 0.29.0 / 2.14.4 / 2.16.4 / 0.55.0 / 7.3.2 / 9.2.0 | Atuais. |
| Meta Graph API (WhatsApp Cloud) | **v21.0** | **v27.0** | **Corrigido.** A v27.0 é a versão atual (lançada 04/11/2026). A v21.0 é aposentada pela Meta em **21/01/2027** — o código do Amanda quebraria depois dessa data. |
| Evolution API | — | fixar **v2.3.8** | Estável atual (23/11/2026). **Não usar** 2.4.0-rc (pré-lançamento; a partir da 2.4.0 há ativação de licença) nem `:latest`. A Evolution usa protocolo não oficial (Baileys): há risco de banimento do número e os botões interativos podem não funcionar — o cliente tem fallback para texto numerado. |
| Dependências do Amanda **não herdadas** | sqlalchemy, asyncpg, psycopg2, google-genai, pgvector, bcrypt, PyJWT, prometheus-client | — | Não fazem parte do MVP. O `requirements.txt` tem só fastapi, uvicorn, pydantic, pydantic-settings, httpx, icalendar, python-dotenv e pytest. |
| Pin de versões | `>=` (sem pin exato) | `>=` (sem pin exato) | Aceitável para o MVP, mas antes de produção gerar um lock (`pip freeze > requirements.lock`) para o deploy não quebrar com uma atualização futura. |

## 2. Checklist de homologação

Legenda: ✅ verificado localmente · ⚠️ verificado em parte (falta teste ao vivo) · ❌ não feito.

| # | Item | Resultado | Evidência (04/12/2026) |
|---|---|---|---|
| 1 | Webhook responde em menos de 5 segundos | ✅ | Smoke test ao vivo (servidor local): `/health` 200 em 0,035s; `POST /webhook` 0,011s; 9 testes pytest em 0,70s. |
| 2 | Agenda sem conflito | ✅ | Teste `test_booking_conflict_returns_409` + smoke test: segundo agendamento no mesmo horário retorna 409. Trava por slot em `app/store.py`. |
| 3 | Lembrete 1 dia antes e 2h antes | ⚠️ | `schedule_reminders` cria D-1 e H2 (teste `test_schedule_reminders_creates_d1_and_h2`); worker dispara o H2 vencido e marca SENT (teste em dry-run). **Envio real via WhatsApp não testado** (sem credenciais). Detalhe correto: agendamento "amanhã 10h" não cria D-1, porque 24h antes já passou. |
| 4 | Quando não sabe, chama o dono | ✅ | Teste `test_human_handoff_when_customer_asks_for_owner`: "quero falar com o dono" ativa `HUMAN_HANDOFF`. Texto desconhecido volta ao menu; endpoint `POST /conversations/{id}/handoff` existe. |
| 5 | Multi-tenant: segundo WhatsApp sem misturar agendas | ⚠️ | Teste `test_second_business_has_separate_agenda`: mesmo horário agendado nos dois negócios, ambos 201. Painel `/panel` + `POST /api/v1/businesses` cadastra o 2º negócio. **Não testado com 2 números reais conectados** — o isolamento por `display_phone_number` no webhook ainda não foi verificado ao vivo. |
| 6 | Botões interativos | ⚠️ | Código portado do Amanda (`send_interactive_buttons`, máx. 3 botões) com fallback para texto numerado. **Não testado ao vivo**; no Baileys (Evolution) os botões podem não aparecer — nesse caso o cliente usa o fallback. |
| 7 | Painel do segundo negócio | ✅ | `GET /panel` 200; cadastro via formulário/JSON; lista negócios, conversas e agendamentos. Painel do Amanda (Next.js + JWT) e do Mantto (CRM Next.js) não foram reaproveitados — pesados demais para o MVP; ver `docs/adaptacao.md`. |

## 3. O que foi testado ao vivo (sem credenciais reais)

- Servidor `uvicorn` local: `/health` 200, `/panel` 200, verificação GET do webhook 200 com `hub.challenge`, `POST /webhook` com payload Meta e simples (`processed: 1`), agendamento 201 com link do Google Agenda, conflito 409, lista de negócios.
- Worker de lembretes: H2 vencido disparado em dry-run e marcado SENT; D1 segue PENDING.
- Testes automatizados: **9 passed** (`pytest tests/ -q`), `python -m py_compile` OK em todos os `.py`.

## 4. Parecer — já pode ir para produção?

**Não. Ainda não pode ser oferecido a uma barbearia como produto pronto.**

O MVP está homologado **para o piloto controlado de 7 dias grátis com 1 barbearia**, e só depois destes 5 itens, nesta ordem:

1. **Teste ao vivo com número real (obrigatório).** Conectar o WhatsApp do próprio Gustavo (Meta Cloud API, recomendado — oficial) e testar com o próprio número e 2 amigos: receber "oi", ver preços, agendar de verdade, receber o lembrete e o handoff. Sem isso, o envio real nunca foi provado.
2. **Persistência.** Hoje tudo vive em memória: se o servidor reiniciar, conversas, agendamentos e lembretes somem. Para produção, migrar `app/store.py` para Postgres (a semântica já está isolada; usar `with_for_update(skip_locked=True)` como no Amanda).
3. **Login no painel.** O `/panel` hoje não tem autenticação — não expor na internet sem login.
4. **Escrita automática no Google Agenda do dono.** Hoje o cliente recebe um link para adicionar no próprio Google Agenda; o dono ainda não recebe o evento automaticamente na agenda dele.
5. **Deploy com HTTPS + segredos.** Servidor público com HTTPS (o webhook da Meta exige), `.env` com os segredos fora do repositório e `requirements.lock` gerado.

Depois do piloto de 7 dias com esses 5 itens resolvidos, o parecer pode mudar para "pronto para oferecer". O próximo passo imediato é o item 1 — Semana 2 do plano (12 a 18 de dezembro).

## 5. Roteiro do teste ao vivo (Semana 2)

1. Subir o servidor com `RUN_FOLLOWUP_WORKER=true` e as credenciais Meta Cloud no `.env`.
2. No painel do Meta, apontar o webhook para `POST /api/v1/whatsapp/webhook` e confirmar a verificação GET.
3. Do próprio número: "oi" -> menu; "preço" -> tabela; "agendar" -> Corte -> amanhã -> 10:00 -> "sim".
4. Conferir no painel: conversa, agendamento CONFIRMED e 2 lembretes criados.
5. Repetir com 2 amigos (um deles em outro horário) e forçar um conflito (mesmo horário) para ver o 409/mensagem de ocupado.
6. Cadastrar a 2ª barbearia no painel e repetir o agendamento no mesmo horário — as agendas não podem se misturar.
7. Aguardar o lembrete 2h antes (ou forçar o horário do lembrete) e confirmar o recebimento no WhatsApp.
