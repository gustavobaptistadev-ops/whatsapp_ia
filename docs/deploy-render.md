# Deploy gratuito no Render — TáMarcado (homologação)

Enquanto o acesso à AWS não se resolve, o TáMarcado roda no plano
gratuito do Render. Nada na AWS foi alterado — o servidor
tamarcado-prod continua como está.

## O que foi criado

- `render.yaml` (na raiz do repositório): Blueprint do Render com
  - serviço web `tamarcado` (Docker, plano gratuito, região Ohio),
    com `startCommand` que roda a migração e sobe o uvicorn na `$PORT`;
  - banco `tamarcado-db` (Postgres 16 gratuito), ligado ao serviço
    pela `DATABASE_URL`.
- Este documento.

## Como (re)criar o serviço no Render

1. No dashboard do Render: **New + > Blueprint** e conecte o
   repositório `gustavobaptistadev-ops/whatsapp_ia` (branch `main`).
2. Na criação, o Render pede as variáveis marcadas com `sync: false`:
   - `WHATSAPP_ACCESS_TOKEN` — token temporário da Meta. Ele expira.
     Gere um novo em developers.facebook.com (app TáMarcado >
     WhatsApp > API Setup) e cole no Render em **Environment**.
   - `WHATSAPP_VERIFY_TOKEN` — o mesmo valor que está no `.env` do
     servidor AWS (é o token que a Meta usa para verificar o webhook).
3. Aguarde o deploy e confira:
   - `https://tamarcado.onrender.com/health` — esperado
     `{"status": "ok", "businesses": ["barbearia-teste-aguas-claras"], "store": "postgres"}`
   - `https://tamarcado.onrender.com/panel` — HTTP 200.

## Limites do plano gratuito (verificado em 05/12/2026)

- Web service: 512 MB RAM, 750 h/mês. **Dorme após 15 min sem
  tráfego** — a primeira requisição depois disso demora ~1 min para
  acordar. Para homologação é aceitável; para um cliente real, não.
- Postgres gratuito: 1 GB, **expira 30 dias após a criação**, com
  14 dias de carência para upgrade antes de apagar os dados.
  Antes do dia 30, faça backup:
  `pg_dump <DATABASE_URL externa> > backup-tamarcado.sql`
  e, se precisar, crie um banco novo e restaure.
- Sem cartão de crédito e sem custo. O Render não cobra nada no
  plano gratuito.

## O que ainda falta depois do deploy

- **Token da Meta**: o token temporário expira (o que está no servidor
  AWS pode já estar expirado). Sem token válido, o bot não consegue
  enviar mensagens pelo WhatsApp — mas o painel, a agenda e o banco
  funcionam normalmente.
- **Webhook da Meta**: configurar no app TáMarcado
  (developers.facebook.com) a URL do Render:
  `https://tamarcado.onrender.com/api/v1/whatsapp/webhook`
  com o verify token. Só depois disso as mensagens que chegam no
  WhatsApp alcançam o servidor sozinhas. Hoje, no AWS, isso também
  não está configurado.
- **Agendamento de teste (Corte 07/12 às 14h)**: ele existe só na
  memória do processo AWS e **se perde** se aquele processo morrer.
  Não há migração automática. Refaça o agendamento pelo WhatsApp
  (ou pelo painel) depois que o Render estiver no ar.
- **Onboarding** (`/onboarding`, de 05/12) ainda não está no `main`
  remoto — este deploy não o inclui.

## Renovar o token da Meta quando expirar

1. Abra developers.facebook.com, app **TáMarcado** > WhatsApp >
   API Setup (ou "Configuração da API").
2. Em "Token de acesso temporário", gere um novo e copie.
3. No Render, abra o serviço `tamarcado` > **Environment**, edite
   `WHATSAPP_ACCESS_TOKEN`, salve — o Render reinicia o serviço
   sozinho.
4. Teste enviando "Oi" para o número de teste no WhatsApp e veja
   se o bot responde; confira o `/health` depois do reinício.
