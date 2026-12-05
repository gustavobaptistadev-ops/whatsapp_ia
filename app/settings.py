"""Configurações centrais carregadas via variáveis de ambiente.

Adaptado de ``ia_amanda_completo`` (``apps/api/amanda_api/config.py``).
Mantidos: WhatsApp híbrido (Meta Cloud API ou Evolution API) e modo de ambiente.
Removidos: Supabase/PostgreSQL, JWT, Gemini/RAG, LGPD/CFM — o MVP de barbearia
não precisa deles (ver ``docs/adaptacao.md``).
"""
from __future__ import annotations

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configurações da automação de WhatsApp para barbearias e salões."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Aplicação
    app_env: str = "development"
    app_name: str = "Automacao WhatsApp — Barbearias"
    cors_origins: str = "http://localhost:3000"

    # WhatsApp híbrido (Meta Cloud API Oficial ou Evolution API)
    # Meta Cloud é o provedor padrão: oficial, sem risco de banimento do número.
    # Evolution serve para testes rápidos, mas usa protocolo não oficial
    # (Baileys) e os botões interativos podem não funcionar nele.
    whatsapp_provider: str = "meta_cloud"
    whatsapp_verify_token: SecretStr = SecretStr("")
    whatsapp_app_secret: SecretStr = SecretStr("")
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: SecretStr = SecretStr("")
    # v27.0 é a versão atual do Graph API (04/11/2026). A v21.0 do Amanda
    # é aposentada pela Meta em 21/01/2027 — não usar.
    whatsapp_api_version: str = "v27.0"
    evolution_api_url: str = ""
    evolution_api_key: SecretStr = SecretStr("")
    evolution_instance_name: str = "barbearia"

    # Persistência em Postgres (Item 1 da evolução, 05/12/2026).
    # Sem DATABASE_URL, a aplicação usa o store em memória e os dados
    # somem ao reiniciar. Com ela, STORE vira PostgresStore (ver
    # app/store.py) e os dados sobrevivem a reinício. A senha fica só
    # no .env do servidor — nunca no repositório.
    database_url: SecretStr = SecretStr("")

    # Worker de lembretes em segundo plano (D-1 e 2h)
    run_followup_worker: bool = False
    followup_poll_seconds: int = 60

    # Alertas operacionais (Discord / Slack / Teams) — opcional
    alert_webhook_url: SecretStr = SecretStr("")

    @property
    def cors_origins_list(self) -> list[str]:
        """Retorna lista sanitizada de origens CORS."""
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        """Indica se o serviço está em produção."""
        return self.app_env.strip().lower() in {"production", "prod"}

    @property
    def is_testing(self) -> bool:
        """Indica se o serviço está em testes automatizados."""
        return self.app_env.strip().lower() in {"testing", "test", "ci"}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Retorna instância cacheada de Settings."""
    return Settings()


settings = get_settings()
