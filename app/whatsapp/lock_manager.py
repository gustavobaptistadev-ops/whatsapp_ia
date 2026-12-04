from __future__ import annotations

import asyncio

_phone_locks: dict[str, asyncio.Lock] = {}
_global_lock = asyncio.Lock()


async def get_phone_lock(phone: str) -> asyncio.Lock:
    """Retorna um lock assíncrono exclusivo por número de telefone.

    Serializa requisições concorrentes disparadas pelo MESMO contato
    (rajadas de mensagens / burst window / retries da Meta) sem bloquear
    ou impactar mensagens de outros pacientes.
    """
    clean_phone = phone.strip()
    if clean_phone in _phone_locks:
        return _phone_locks[clean_phone]

    async with _global_lock:
        if clean_phone not in _phone_locks:
            _phone_locks[clean_phone] = asyncio.Lock()
        return _phone_locks[clean_phone]
