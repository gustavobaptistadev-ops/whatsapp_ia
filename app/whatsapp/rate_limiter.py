from __future__ import annotations

import time
from collections import defaultdict


class SlidingWindowRateLimiter:
    """Rate limiter em janela deslizante por chave (telefone ou IP).

    Protege o sistema contra abusos, ataques de flooding e custos excessivos
    de APIs externas (Meta Cloud e Google Gemini).
    """

    def __init__(self, max_requests: int = 25, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._history: dict[str, list[float]] = defaultdict(list)

    def is_allowed(self, key: str) -> bool:
        """Verifica se a chave excedeu a cota de requisições na janela atual."""
        now = time.monotonic()
        clean_key = key.strip()
        timestamps = self._history[clean_key]

        # Descarta timestamps expirados fora da janela
        cutoff = now - self.window_seconds
        valid_timestamps = [ts for ts in timestamps if ts > cutoff]
        self._history[clean_key] = valid_timestamps

        if len(valid_timestamps) >= self.max_requests:
            return False

        valid_timestamps.append(now)
        return True

    def reset(self, key: str) -> None:
        """Reseta histórico de requisições para a chave informada."""
        self._history.pop(key.strip(), None)


phone_rate_limiter = SlidingWindowRateLimiter(max_requests=25, window_seconds=60.0)
