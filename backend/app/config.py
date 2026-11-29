"""Configuração lida de variáveis de ambiente (ou do arquivo .env).

Nada de senha ou segredo escrito no código: tudo vem do ambiente.
Localmente, o docker compose lê o .env; na nuvem, os valores virão do
AWS Secrets Manager (Fase 3).
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Lê o .env da pasta atual e o da raiz do repositório (quando roda dentro de backend/)
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    app_name: str = "Gestão à Vista Microsoft"
    environment: str = "local"

    # postgresql+psycopg://usuario:senha@host:porta/banco
    database_url: str = "postgresql+psycopg://gestao:gestao@localhost:5432/gestao"
    # redis://host:porta/numero-do-banco
    redis_url: str = "redis://localhost:6379/0"

    # --- Microsoft Graph (Fase 2) ---
    # Não são segredos (o login é delegado, sem client secret), mas ficam no .env
    graph_tenant_id: str | None = None
    graph_client_id: str | None = None

    # "validation": dados só em memória, nada é gravado (validação com tenant real)
    # "database": snapshots gravados no PostgreSQL (vem depois)
    data_mode: str = "validation"

    # --- Parâmetros das regras (configuráveis pelo menu de Configurações na Fase 4) ---
    inactive_days: int = 30
    min_windows_version: str = "10.0.26100"  # Windows 11 24H2
    max_groups_per_user: int = 5
    failed_signin_threshold: int = 5
    signin_lookback_days: int = 7

    # Origens que o navegador pode usar para chamar a API (CORS)
    cors_origins: list[str] = ["http://localhost:3000", "http://localhost:5173"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
