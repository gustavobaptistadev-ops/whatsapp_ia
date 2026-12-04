"""Modelos do módulo WhatsApp.

No Amanda estes eram modelos SQLAlchemy (``Conversation`` e ``ChatMessage``
com ``clinic_id``/``patient_id``). No MVP os mesmos modelos vivem como
dataclasses em ``app/store.py`` — este módulo só reexporta, para manter
o mesmo ponto de importação do código original.
"""
from __future__ import annotations

from app.store import ChatMessage, Conversation

__all__ = ["VALID_CHAT_ROLES", "ChatMessage", "Conversation"]


VALID_CHAT_ROLES = frozenset({"user", "assistant", "human_agent", "system"})
