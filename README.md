# Automação de WhatsApp — Barbearias e Salões (Brasília)

Responde preço e horários, agenda o horário e lembra o cliente um dia antes e 2h antes.
Para barbearias e salões em Águas Claras, Taguatinga e Guará.

## Origem

Reaproveitamento do repositório privado `ia_amanda_completo` (Gustavo):
triagem clínica, agendamento e atendimento via WhatsApp com Evolution API,
botões interativos, roteamento multi-tenant e RAG com Gemini.

O que foi mantido como base:
- Webhook de WhatsApp (Evolution API)
- Roteamento por negócio (multi-tenant): cada barbearia tem seu número e sua agenda
- Agendamento com trava de horário (não agenda dois clientes no mesmo slot)
- Botões interativos no WhatsApp

O que foi tirado / simplificado para este nicho:
- Triagem clínica, anamnese SOAP, RAG clínico e compliance LGPD de saúde
- Substituído por: preço, serviços, horários, endereço e agendamento simples

## O que a automação faz (MVP — Semana 2)

1. Responde "qual o preço?", "quais horários?" e "onde fica?" em menos de 5 segundos
2. Agenda: cliente escolhe dia e hora, cai no Google Agenda do dono
3. Lembrete automático 1 dia antes e 2h antes, para diminuir falta
4. Se não entender, passa para o dono no WhatsApp

## Estrutura

```
app/
  main.py          # FastAPI + webhook do WhatsApp (Evolution)
  config.py        # Configuração por negócio (serviços, preços, horários)
  booking.py       # Agendamento com trava de slot
  reminders.py     # Lembretes 1 dia antes e 2h antes
docs/
  adaptacao.md     # O que copiar do ia_amanda_completo, arquivo por arquivo
```

## Rodar local

```bash
cp .env.example .env
# preencha EVOLUTION_API_URL, EVOLUTION_API_KEY e o número do negócio
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Preço sugerido

- Implantação: R$ 490 a R$ 990, só uma vez
- Mensalidade: R$ 197 a R$ 297 por mês
- Primeiro cliente: 7 dias de teste grátis

## Meta

- 1 cliente em teste em dezembro
- 2 clientes pagando em janeiro
- Com 2 clientes a R$ 247/mês, são R$ 494/mês de renda que não depende de hora rodada
