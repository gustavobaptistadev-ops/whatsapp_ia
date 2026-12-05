# Evolution API — conexão WhatsApp (barbearia de teste)

Data: 04/12/2026. Negócio de teste: **Barbearia Teste Águas Claras**
(slug `barbearia-teste-aguas-claras`, WhatsApp **5561999612495**, provedor
`evolution`, instância prevista **`barbearia`**).

## Estado final (04/12/2026, ~18h20)

**NÃO conectado. QR code NÃO foi gerado. Nenhuma mensagem foi enviada.**

O que está pronto:

- **PostgreSQL 16.15** instalado via apt e rodando (cluster `16/main`,
  porta 5432, `shared_buffers = 32MB`). Banco `evolution_api`, usuário
  `evolution` (senha local de teste, só no `.env` da Evolution).
- **Redis 7.0.15** rodando (`redis-cli ping` → `PONG`, porta 6379,
  `maxmemory 64mb`, sem persistência — só cache).
- **Código da Evolution v2.3.8** clonado em `~/workspace/evolution/api/`
  (tag `2.3.8`, commit `182c255`, `package.json` versão `2.3.8`).
- **`.env` da Evolution** preparado em `~/workspace/evolution/api/.env`:
  `SERVER_PORT=8080`, `SERVER_URL=http://127.0.0.1:8080`,
  `DATABASE_PROVIDER=postgresql`,
  `DATABASE_CONNECTION_URI=postgresql://evolution:***@localhost:5432/evolution_api`,
  `CACHE_REDIS_ENABLED=false`, `AUTHENTICATION_API_KEY` gerada
  (48 caracteres hex, guardada também em `/tmp/evolution-api-key.txt`,
  permissão 600). Atenção: o `.gitignore` do repo da Evolution **não**
  lista o `.env` da raiz — nunca commitar esse arquivo.
- **MVP rodando**: `http://127.0.0.1:8000` (`/health` OK), negócio de
  teste cadastrado. Rota do webhook confirmada em
  `app/whatsapp/router.py`: `POST /api/v1/whatsapp/webhook`
  (prefixo `/api/v1/whatsapp`, verificação de assinatura Evolution por
  cabeçalho `apikey` em modo fail-closed).

O que **não** foi concluído:

- `npm install` na Evolution **não terminou**: ficou travado por mais de
  10 minutos na fase de `postinstall` (`patch-package` / `prisma -v`),
  sem progresso no log, e foi interrompido. `node_modules/` ficou
  parcial (675 MB, 724 pacotes). Não foram executados `db:generate`,
  `db:deploy` (migrations), `build` nem `start`.
- Servidor Evolution **não está rodando** (nada na porta 8080).
- Instância `barbearia` **não foi criada**; webhook da Evolution **não
  foi apontado** para o MVP; **QR code não existe** — não há arquivo
  `qr-evolution.png` e nenhum foi inventado.
- O `.env` do MVP (`~/workspace/automacao-whatsapp-barbearias/.env`)
  **não** foi configurado com `EVOLUTION_API_URL` /
  `EVOLUTION_API_KEY`, de propósito (ver bloqueio abaixo).

## Bloqueio — é preciso a confirmação do Gustavo

Ao inspecionar o conteúdo do repositório clonado, o sistema sinalizou
falha numa verificação de risco de execução: o código da Evolution
(terceiros) pode executar código durante o processamento comum
(`postinstall`, `prepare`/husky, patches). Por isso, os passos
restantes — terminar o `npm install`, compilar/rodar a Evolution,
criar a instância e gerar o QR — **só podem continuar com a
confirmação explícita do Gustavo**, em palavras claras, de que ele
quer rodar esse código de terceiros neste ambiente.

## Por que não foi viável terminar aqui (mesmo antes do bloqueio)

- **Sem Docker** neste VM (`docker: command not found`) — caminho
  oficial da Evolution é Docker Compose.
- **Sem Postgres/Redis** pré-instalados — foi preciso instalar via apt.
- **Memória**: 8 GB totais, mas só ~500–700 MB livres durante o
  `npm install` (recomendado para a pilha: a partir de 4 GB para um
  piloto). O `apt-get update` chegou a travar o serviço uma vez e
  derrubou o servidor do MVP (foi religado; `/health` OK).
- **Espelho apt lento**: `mirror.cogentco.com` travava o `apt-get
  update`; foi removido de `/etc/apt/sources.list.d/ubuntu.sources`
  (backup em `ubuntu.sources.bak`), deixando só
  `azure.archive.ubuntu.com` — depois disso o update levou 8 s.
- A Evolution v2.3.8 **exige PostgreSQL ou MySQL** (não há SQLite) e
  Redis é opcional (`CACHE_REDIS_ENABLED=false` funciona). Versões
  fixadas conforme a homologação: **v2.3.8 estável (23/11/2026)** —
  não usar `2.4.0-rc` nem `:latest`.

## Passos restantes (após a confirmação do Gustavo)

1. Na pasta `~/workspace/evolution/api/`:
   `export NODE_OPTIONS=--max-old-space-size=768` e `npm install`
   (terminar; se travar de novo no `postinstall`, investigar
   `patch-package`/husky antes de insistir).
2. `export DATABASE_PROVIDER=postgresql && npm run db:generate`
   e `npm run db:deploy` (aplica as migrations no banco
   `evolution_api`).
3. Subir a Evolution: `npm run start` (tsx, sem build) ou
   `npm run build && npm run start:prod`, na porta **8080**
   (`http://127.0.0.1:8080`).
4. Criar a instância `barbearia` com o webhook do MVP:
   `POST http://127.0.0.1:8080/instance/create` com
   `apikey` (a chave gerada) e, na criação ou em
   `POST /webhook/set/barbearia`, `webhookUrl` =
   `http://127.0.0.1:8000/api/v1/whatsapp/webhook` — atenção: a
   Evolution precisa alcançar esse endereço; como o MVP está só em
   `127.0.0.1`, o webhook só funciona enquanto os dois rodarem na
   mesma máquina.
5. `GET /instance/connect/barbearia` → obter o QR code, salvar em
   `~/workspace/automacao-whatsapp-barbearias/qr-evolution.png` e
   o Gustavo escaneia com o **WhatsApp Business** do número
   5561999612495.
6. Confirmar `GET /instance/connectionState/barbearia` = `open` e
   só então testar o envio/recebimento com o próprio número.

## Alternativa mais simples (recomendada se a Evolution travar)

**Meta Cloud API (oficial) com o número de teste da Meta**: o MVP já
tem esse provedor como padrão (Graph API v27.0), não precisa de
Postgres/Redis/servidor extra nem de QR code, e não há risco de
banimento do número. Passos: criar o app no Meta for Developers,
usar o número de teste gratuito do WhatsApp Manager, apontar o
webhook para `POST /api/v1/whatsapp/webhook` e preencher no `.env`
do MVP `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN` e
`WHATSAPP_VERIFY_TOKEN`. O teste ao vivo do fluxo (preço → agendar
→ lembrete) é o mesmo.

## Referências

- Homologação: `docs/homologacao.md` (§ 1 versões, § 4 parecer —
  piloto de 7 dias só após teste ao vivo, Postgres, login no painel,
  escrita no Google Agenda e deploy HTTPS).
- Repositório clonado: `~/workspace/evolution/api/` (tag `2.3.8`).
- Chave da API da Evolution (não commitar, não enviar por chat):
  `~/workspace/evolution/api/.env` e `/tmp/evolution-api-key.txt`.
