"""Verificação de persistência — prova que o agendamento sobrevive a reinício.

Uso (com um Postgres rodando):
    DATABASE_URL=postgresql://tamarcado:senha@127.0.0.1:5432/tamarcado_test \
        python scripts/verify_postgres.py book    # cria um agendamento e sai
    DATABASE_URL=postgresql://tamarcado:senha@127.0.0.1:5432/tamarcado_test \
        python scripts/verify_postgres.py check   # outro processo: o agendamento
                                                  # tem que continuar lá

Cada modo roda num processo separado — é a simulação do reinício do
servidor. Também é o script do runbook de deploy (ver docs/postgres.md).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, timedelta

# O script roda como `python scripts/verify_postgres.py`: o Python coloca
# `scripts/` no sys.path, não a raiz do projeto — adiciona a raiz aqui.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# DATABASE_URL tem que estar no ambiente ANTES de importar app.store,
# porque o backend é escolhido na importação do módulo.
DSN = os.environ.get("DATABASE_URL", "")
if not DSN:
    print("DATABASE_URL não definido.", file=sys.stderr)
    raise SystemExit(2)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.store import STORE  # noqa: E402

DAY = (date.today() + timedelta(days=3)).isoformat()


def book() -> int:
    with TestClient(app) as client:
        health = client.get("/health").json()
        print("health:", json.dumps(health))
        assert health["store"] == "postgres", f"backend não é postgres: {health}"
        resp = client.post(
            "/api/v1/agenda/book",
            json={
                "date": DAY,
                "time": "10:00",
                "customer_phone": "5561999612495",
                "customer_name": "Teste Persistência",
                "service": "Corte",
            },
        )
        print("book:", resp.status_code, resp.text)
        assert resp.status_code == 201, resp.text
        print(f"Agendamento criado para {DAY} às 10:00 — processo vai encerrar.")
    return 0


def check() -> int:
    with TestClient(app) as client:
        health = client.get("/health").json()
        print("health:", json.dumps(health))
        assert health["store"] == "postgres", f"backend não é postgres: {health}"
        resp = client.get("/api/v1/agenda/appointments", params={"date": DAY})
        print("appointments:", resp.status_code, resp.text)
        assert resp.status_code == 200, resp.text
        items = resp.json()
        assert len(items) == 1, f"esperava 1 agendamento, achei {len(items)}"
        assert items[0]["time"] == "10:00"
        assert items[0]["service"] == "Corte"
        assert items[0]["status"] == "CONFIRMED"
        print("OK: o agendamento sobreviveu ao reinício do processo.")
    return 0


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "book":
        raise SystemExit(book())
    if mode == "check":
        raise SystemExit(check())
    print("Uso: verify_postgres.py [book|check]", file=sys.stderr)
    raise SystemExit(2)
