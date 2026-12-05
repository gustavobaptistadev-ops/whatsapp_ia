"""Aplica o esquema do Postgres — migração/criação das tabelas.

Uso:
    DATABASE_URL=postgresql://usuario:senha@host:5432/banco \
        python -m app.db.migrate

É idempotente (CREATE TABLE/INDEX IF NOT EXISTS) e pode rodar quantas
vezes for preciso. A aplicação também aplica o esquema sozinha na
primeira subida com DATABASE_URL — este script serve para aplicar e
conferir explicitamente antes do deploy, e para o runbook do servidor.
"""
from __future__ import annotations

import os
import sys

import psycopg

from app.db.postgres_store import SCHEMA_PATH


def main() -> int:
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn:
        print("DATABASE_URL não definido. Defina-o e rode de novo.", file=sys.stderr)
        return 2
    masked = dsn.split("@")[-1] if "@" in dsn else dsn
    print(f"Aplicando esquema em {masked} ...")
    with psycopg.connect(dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
            cur.execute("SELECT key, value FROM meta")
            print("meta:", dict(cur.fetchall()))
            cur.execute(
                "SELECT table_name FROM information_schema.tables"
                " WHERE table_schema = 'public' ORDER BY table_name"
            )
            tables = [row[0] for row in cur.fetchall()]
    print(f"Tabelas: {', '.join(tables)}")
    print("Esquema aplicado com sucesso.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
