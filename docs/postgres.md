# Postgres — persistência do TáMarcado (Item 1 da evolução, 05/12/2026)

Antes, tudo vivia em memória: se o servidor reiniciasse, conversas,
agendamentos e lembretes sumiam (item 2 da homologação,
`docs/homologacao.md`). Agora os dados vivem no Postgres.

## Como funciona

- `app/db/schema.sql` — 8 tabelas + índice único de slot (a trava
  anti-conflito de verdade): `businesses`, `customers`, `conversations`,
  `messages`, `appointments`, `followups`, `waitlist`, `seen_message_ids`.
- `app/db/postgres_store.py` — `PostgresStore`, mesma interface do store
  em memória, com *write-through*: cada criação ou mudança é gravada no
  banco na hora; na subida, tudo é lido de volta para a memória.
- `app/store.py` — com `DATABASE_URL` definido, `STORE` é o Postgres;
  sem ele, continua em memória (é assim que os testes atuais rodam).
- `app/settings.py` — `DATABASE_URL` (senha só no `.env` do servidor).
- `docker-compose.yml` + `Dockerfile` — app + Postgres 16 com volume
  persistente (`postgres_data`).
- `app/db/migrate.py` — aplica o esquema (idempotente).
- `scripts/verify_postgres.py` — prova de reinício: `book` num processo,
  `check` noutro.

`/health` agora mostra o backend: `{"status": "ok", "store": "postgres"}`.

## Testes

Sem banco, os 17 testes normais passam e os 3 de Postgres são pulados.
Com banco local (Postgres 16):
```
TEST_DATABASE_URL=postgresql://tamarcado:senha@127.0.0.1:5432/tamarcado_test \
    python -m pytest tests/ -q
# 20 passed
```
Os 3 testes novos (`tests/test_postgres_persistence.py`):
1. *roundtrip* — grava negócio, cliente, conversa, mensagem, agendamento,
   lembrete e lista de espera; abre um store novo do zero e confere tudo.
2. *slot único* — o índice do banco recusa o segundo agendamento no
   mesmo horário com `ValueError("Horário já ocupado...")`.
3. *reinício* — dois processos: o primeiro agenda e morre; o segundo
   encontra o agendamento. Verificado também pelo fluxo do WhatsApp:
   conversa em `DONE` + agendamento confirmado sobreviveram ao reinício.

## Deploy no servidor (tamarcado-prod) — runbook

Pré-requisito: acesso ao servidor (EC2 Instance Connect) e o `.env`
atual de `/opt/tamarcado/whatsapp_ia` guardado.

1. **Salvar o agendamento de teste que está na memória do servidor.**
   O agendamento Corte em 07/12 às 14h (id `ac8c7a4d7d08`) só existe na
   memória do processo atual — o banco novo não o conhece. Antes de
   trocar o backend, exporte-o:
   ```
   curl http://127.0.0.1:8000/api/v1/agenda/appointments
   ```
   Anote data, hora, telefone e serviço. Depois do deploy, recrie-o com
   `POST /api/v1/agenda/book` (o mesmo endpoint do teste) — ou aceite
   perdê-lo: é um agendamento de teste, e o fluxo pode ser refeito em
   1 minuto pelo WhatsApp. Não há migração automática dele porque a
   origem é a RAM do processo, não um arquivo.
2. **Sincronizar o código** (ver o registro de sincronização do
   repositório `whatsapp_ia`) para `/opt/tamarcado/whatsapp_ia`.
3. **No `.env` do servidor**, trocar a senha de exemplo e manter os
   valores reais de WhatsApp que já estão lá:
   ```
   DATABASE_URL=postgresql://tamarcado:SENHA_FORTE@postgres:5432/tamarcado
   POSTGRES_USER=tamarcado
   POSTGRES_PASSWORD=SENHA_FORTE
   POSTGRES_DB=tamarcado
   ```
   A senha do banco é nova — invente uma forte e guarde-a só no servidor.
4. **Subir com o compose** (o `uvicorn` solto que roda hoje deve ser
   parado antes, senão duas apps disputam a porta 8000):
   ```
   cd /opt/tamarcado/whatsapp_ia
   docker compose up -d --build
   docker compose exec app python -m app.db.migrate
   curl http://127.0.0.1:8000/health
   # esperado: {"status": "ok", "businesses": ["barbearia-teste-aguas-claras"], "store": "postgres"}
   ```
5. **Prova de reinício no servidor:**
   ```
   docker compose exec app python scripts/verify_postgres.py book
   docker compose restart app
   docker compose exec app python scripts/verify_postgres.py check
   ```
6. **Recriar o agendamento de teste** (passo 1), se quiser mantê-lo.

## Backup

O volume `postgres_data` guarda tudo. Antes de qualquer mudança grande:
```
docker compose exec postgres pg_dump -U tamarcado tamarcado > backup-tamarcado.sql
```
Restaurar: `psql -U tamarcado tamarcado < backup-tamarcado.sql`.
Ainda falta um backup automático agendado — fica para depois do piloto.

## Limites conhecidos

- As mensagens são carregadas todas na memória na subida; com muitos
  meses de histórico, arquivar as antigas.
- Um só processo da app por vez; entre processos, a garantia de slot é
  o índice único, não o lock em memória.
- O token temporário da Meta continua expirando — o `.env` precisa do
  token novo quando expirar (não é problema do banco).
