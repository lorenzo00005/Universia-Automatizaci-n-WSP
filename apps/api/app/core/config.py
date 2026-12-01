"""Configuración leída de variables de entorno (ver .env.example)."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    app_name: str = "Universia Automatización WSP"
    public_url: str = "http://localhost"
    # Prefijo bajo el que Caddy publica la API (para que /docs encuentre openapi.json).
    root_path: str = ""

    # Postgres: la app se conecta con un rol SIN privilegios de dueño para que RLS aplique.
    database_url: str = "postgresql+asyncpg://universia_app:universia_app@localhost:5432/universia"
    # Las migraciones corren con el dueño del esquema.
    database_migrations_url: str = (
        "postgresql+asyncpg://universia:universia@localhost:5432/universia"
    )
    redis_url: str = "redis://localhost:6379/0"

    # Clave Fernet para cifrar tokens de terceros en la base.
    encryption_key: str = Field(default="")
    session_cookie_name: str = "universia_session"
    session_ttl_hours: int = 24 * 14
    magic_link_ttl_minutes: int = 15

    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_tls: bool = False
    email_from: str = "Universia <hola@example.com>"

    # WhatsApp Cloud API (Meta). Vacíos en local: se usa el simulador.
    meta_app_secret: str = ""
    meta_verify_token: str = ""
    meta_graph_version: str = "v21.0"
    meta_graph_url: str = "https://graph.facebook.com"
    # phone_number_id de nuestra línea interna compartida (ADR 0001).
    whatsapp_internal_phone_number_id: str = ""

    # LLM (Anthropic). Sin API key el asistente responde un aviso y deriva a una persona.
    anthropic_api_key: str = ""
    agent_model: str = "claude-sonnet-5-5"
    router_model: str = "claude-haiku-5-5"
    agent_max_tool_rounds: int = 6
    agent_history_messages: int = 30
    approval_ttl_hours: int = 24

    # Archivos (audios, comprobantes, PDFs). Sin endpoint se guardan en disco (media_dir).
    s3_endpoint: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = "universia"
    media_dir: str = "media"
    max_media_mb: int = 16
    # Transcripción local con Whisper (faster-whisper). Vacío = no transcribe.
    stt_model: str = "small"

    sentry_dsn: str = ""
    log_level: str = "INFO"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
