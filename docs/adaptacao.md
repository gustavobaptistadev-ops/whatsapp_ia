# Adaptação do ia_amanda_completo

Fonte: `gustavobaptistadev-ops/ia_amanda_completo` (privado, último commit 27/11/2026).

## Copiar como está

- Webhook de WhatsApp com debounce (janela de burst)
- Roteamento multi-tenant por número do negócio
- Botões interativos no WhatsApp
- Rate limiting e alertas operacionais
- Worker em segundo plano

Commits de referência no Amanda:
- `feat(phase-1): interactive whatsapp buttons, rate limiting, operational alerts and csv report export`
- `feat(core): harden concurrency, multi-tenant whatsapp routing, fuzzy matching and background worker`
- `feat(evolution): active waitlist smart fill, SOAP clinical anamnesis and 1-click EHR clipboard bridge`

## Adaptar

- Trocar o fluxo de triagem clínica por: serviço -> dia -> hora -> confirmação
- Trocar RAG clínico (Supabase pgvector + Gemini) por uma tabela simples de serviços e preços por negócio, em `app/config.py`
- Manter a trava pessimista de slot (`with_for_update()` + rollback) — é o que evita dois agendamentos no mesmo horário
- Manter o webhook da Evolution API; trocar as credenciais por negócio no `.env`

## Tirar

- Anamnese SOAP, triagem clínica, prontuário (EHR) e regras CFM 2.454
- Anonimização LGPD de saúde — manter só o básico: não guardar o conteúdo da conversa além do necessário para o agendamento

## Próximo passo (Semana 2, 12 a 18 de dezembro)

1. Copiar os módulos de WhatsApp do Amanda para `app/`
2. Testar com o próprio número e 2 amigos
3. Checklist do MVP: responde em menos de 5 segundos, agenda sem conflito, envia lembrete, quando não sabe chama o dono
