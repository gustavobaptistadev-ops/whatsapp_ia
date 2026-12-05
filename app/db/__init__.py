"""Persistência em Postgres do TáMarcado (Item 1 da evolução).

Uso:
    from app.db import PostgresStore, SCHEMA_VERSION

A seleção do backend acontece em ``app.store``: com ``DATABASE_URL``
definido, ``STORE`` é um ``PostgresStore``; sem ele, é o store em
memória (comportamento atual, usado pelos testes).
"""
from __future__ import annotations

from app.db.postgres_store import SCHEMA_VERSION, PostgresStore

__all__ = ["SCHEMA_VERSION", "PostgresStore"]
