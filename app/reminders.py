"""Lembretes: 1 dia antes e 2h antes do agendamento.

No MVP, rodar como tarefa agendada (ex: a cada 30 min).
Na Semana 2, ligar ao worker em segundo plano do ia_amanda_completo.
"""


def reminders_due(appointments, now):
    """Retorna os agendamentos que precisam de lembrete agora."""
    due = []
    for appt in appointments:
        hours_before = (appt["when"] - now).total_seconds() / 3600
        if 23 <= hours_before <= 25 or 1.5 <= hours_before <= 2.5:
            due.append(appt)
    return due


def reminder_text(appt):
    return (
        f"Olá {appt['customer']}! Lembrando seu horário na "
        f"{appt['business']}: {appt['service']} dia {appt['date']} às {appt['time']}."
    )
