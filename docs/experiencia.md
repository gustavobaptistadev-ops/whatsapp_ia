# Evolução da experiência — TáMarcado (05/12/2026)

Foco: atendimento excelente e imersão para os **dois lados** — o cliente da
barbearia/salão/clínica no WhatsApp e o dono do negócio no painel.
Nada aqui inventa preços ou depoimentos; os preços de teste continuam os da
Barbearia Teste Águas Claras (Corte R$ 45, Barba R$ 40, Corte + Barba R$ 75).

## 1. Experiência do cliente no WhatsApp — o que foi desenhado

**Tom:** acolhedor e humano. O bot chama o cliente pelo nome quando conhece
("Olá, João!"), faz uma pergunta por vez e sempre dá um exemplo de resposta
("Pode dizer 'hoje', 'amanhã', 'sábado' ou uma data, ex: 12/12").

**Uma pergunta por vez:** serviço → dia → hora → confirmação. Nada de
perguntar serviço, dia e hora na mesma mensagem.

**Confirmação clara:** "Confirmar: Corte — R$ 45, 40 min, dia 07/12 às 14:00
na Barbearia Teste Águas Claras? Responda 'sim' para confirmar ou 'não'
para trocar." Depois de confirmado, o cliente recebe o resumo e o lembrete
de que pode mudar respondendo "reagendar".

**Horário ocupado:** em vez de só "escolha outro", o bot oferece o livre
mais próximo ("Esse horário já está ocupado. O mais próximo livre em 07/12
é 09:00. Quer esse horário? Responda 09:00 ou escolha outro.").

**Reagendar e cancelar fáceis:** a qualquer momento o cliente pode dizer
"reagendar" (cancela o atual e recomeça a escolha do dia, mantendo o
serviço), "cancelar" (cancela mesmo sem o agendamento estar na conversa
atual — busca pelo telefone) e "meu horário" (mostra o agendamento ativo).

**Lembretes:** D-1 e 2h antes, com o nome, o serviço, o dia e a hora, e com
a instrução de como mudar: "Se precisar mudar ou cancelar, responda
REAGENDAR ou CANCELAR aqui mesmo."

**Passagem suave para o dono:** o cliente pode pedir o dono a qualquer
momento ("falar com o dono", "atendente"). E o bot não fica insistindo:
na 2ª mensagem seguida sem entender, ele mesmo chama o dono
("Vou chamar o dono para te ajudar pessoalmente. Ele vai responder aqui
mesmo, só um instante.") e pausa. Se o cliente disser "agendar" durante o
handoff, o bot retoma.

**Dia da semana:** além de "hoje", "amanhã" e DD/MM, o bot entende
"segunda", "terça", "sábado" etc. (próxima ocorrência daquele dia).

## 2. Experiência do dono no painel — o que foi desenhado

O painel (`GET /panel`) agora abre com o que o dono precisa de manhã,
sem ficar no celular:

- **Resumo:** quantos confirmados hoje, quantos próximos, quantas conversas
  precisam de atenção e quantas faltas hoje.
- **Precisam de atenção:** conversas com handoff ativo, com o motivo, e
  botão "Retomar bot" (o dono atende e depois devolve ao bot em 1 toque).
- **Agenda de hoje:** hora, cliente, serviço e status, com ações de 1 toque:
  **Concluir**, **Falta** e **Cancelar**.
- **Próximos agendamentos:** os confirmados futuros, com as mesmas ações.
- **Correção:** o formulário de cadastro de segundo negócio usava serviços
  fixos de exemplo (Corte R$ 40 / Barba R$ 30) que não batiam com o negócio
  cadastrado; agora usa os serviços reais do negócio padrão.

Novos endpoints (ver `app/agenda/router.py`):
`POST /api/v1/agenda/appointments/{id}/complete` e
`POST /api/v1/agenda/appointments/{id}/no-show`.

## 3. O que foi implementado e testado (05/12/2026)

| Arquivo | Mudança |
|---|---|
| `app/whatsapp/flow.py` | Saudação com nome; confirmação com preço; dia da semana; horário ocupado com alternativa mais próxima; "reagendar", "cancelar" por telefone, "meu horário"; agradecimento sem voltar ao menu; handoff após 2 mensagens sem entender; retomada do bot com "agendar" durante o handoff. |
| `app/store.py` | `Conversation.misunderstood_count` (contador de mensagens sem entender). |
| `app/followup/worker.py` | Lembrete com nome, dia em DD/MM e instruções REAGENDAR/CANCELAR. |
| `app/agenda/service.py` | `mark_appointment()` (COMPLETED/NO_SHOW) e `list_appointments(..., statuses=...)`. |
| `app/agenda/router.py` | Endpoints `/complete` e `/no-show`. |
| `app/panel.py` | Resumo, atenção, agenda de hoje, próximos, ações de 1 toque, serviços reais no formulário. |
| `tests/test_experience.py` | 8 testes novos (dia da semana, alternativa, reagendar, meu horário, handoff 2x, cancelar por telefone, lembrete, painel + ações). |
| `tests/test_whatsapp_webhook.py` | Correção de 2 expectativas desatualizadas: painel agora mostra "Barbearia Teste Águas Claras" (não "Barbearia Exemplo") e o lembrete D-1 depende da hora do dia. |

**Testes: 17 passed** (`.venv/bin/python -m pytest tests/ -q`, 05/12/2026).
Antes da mudança a base estava com 2 falhas por expectativas desatualizadas
(nome do negócio de teste e D-1); nenhuma falha nova foi introduzida.
Atenção: os testes de experiência usam um telefone novo a cada teste porque
o rate limiter é de 25 mensagens/min por telefone.

## 4. O que NÃO foi feito agora — depende de decisão do Gustavo

1. **Postgres (persistência).** ✅ Resolvido em 05/12/2026 — ver
   `docs/postgres.md`: com `DATABASE_URL`, o store vira Postgres
   (write-through, esquema idempotente, índice único de slot) e os dados
   sobrevivem a reinício; 20 testes passando, incluindo prova de reinício
   com dois processos. Falta só o deploy no servidor (runbook no mesmo doc).
2. **Login no painel.** O `/panel` continua sem autenticação — não expor na
   internet sem login. Item 3 da homologação.
3. **Escrita automática no Google Agenda do dono.** Hoje só o cliente recebe
   o link para adicionar no próprio Google Agenda. Item 4 da homologação.
4. **HTTPS + webhook real da Meta.** O teste real de 05/12/2026 confirmou
   envio pela Meta, mas a entrada do cliente foi simulada no webhook; o
   webhook da Meta ainda não entrega mensagens reais ao servidor. Item 5
   da homologação (e o token temporário da Meta expira — precisa de token
   permanente / app em produção).
5. **Escolha de profissional no fluxo.** O negócio de teste não tem
   profissionais cadastrados (config: `professionals=[]`); o fluxo não
   pergunta o profissional. Decidir com o Gustavo se o cliente escolhe o
   barbeiro ou se é "quem estiver livre".
6. **Áudio do cliente.** Mensagem de voz ainda vira "[Áudio recebido]" sem
   transcrição. Decidir se vale transcrever (custo/complexidade).
7. **Nada foi publicado no Instagram, nada foi mexido no servidor
   tamarcado-prod e nada foi enviado ao repositório remoto** nesta evolução
   — só código local, testado. Para colocar no servidor, sincronizar com o
   repositório `whatsapp_ia` (ver
   `automacao-whatsapp-barbearias.muse-github-snapshot-sync.json`) e
   reiniciar a aplicação no servidor.
