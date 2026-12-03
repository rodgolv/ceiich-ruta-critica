"""Configuración centralizada con Pydantic v2 para despliegue on-premise CEIICH-UNAM."""

from functools import lru_cache
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Parámetros de entorno validados estrictamente."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    app_name: str = Field(
        default="CEIICH-UNAM Ruta Crítica y Asistencial API",
        alias="APP_NAME",
    )
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # Configuración LLM / Vertex AI
    mock_llm: bool = Field(default=True, alias="MOCK_LLM")
    gcp_project_id: str = Field(default="unam-ceiich-onprem-bridge", alias="GCP_PROJECT_ID")
    gcp_location: str = Field(default="us-central1", alias="GCP_LOCATION")
    vertex_model_name: str = Field(default="gemini-1.5-pro", alias="VERTEX_MODEL_NAME")
    vertex_temperature: float = Field(default=0.1, alias="VERTEX_TEMPERATURE")

    # Persistencia
    database_url: str = Field(
        default=f"sqlite:///{PROJECT_ROOT / 'storage' / 'ceiich_mvp.db'}",
        alias="DATABASE_URL",
    )
    immutable_vault_dir: str = Field(
        default=str(PROJECT_ROOT / "storage" / "immutable_vault"),
        alias="IMMUTABLE_VAULT_DIR",
    )
    sealed_pdf_dir: str = Field(
        default=str(PROJECT_ROOT / "storage" / "sealed_pdfs"),
        alias="SEALED_PDF_DIR",
    )

    # Seguridad Portal / OTP / NOM-151
    otp_ttl_minutes: int = Field(default=60, ge=1, le=1440, alias="OTP_TTL_MINUTES")
    portal_base_url: str = Field(
        default="https://custodia.ceiich.unam.mx/api/v1/portal/expediente",
        alias="PORTAL_BASE_URL",
    )
    nom151_tsa_authority: str = Field(
        default="PSC-UNAM-STUB-NOM-151-SCFI-2016",
        alias="NOM151_TSA_AUTHORITY",
    )

    @property
    def resolved_vault_dir(self) -> Path:
        path = Path(self.immutable_vault_dir)
        if not path.is_absolute():
            path = (PROJECT_ROOT / path).resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def resolved_pdf_dir(self) -> Path:
        path = Path(self.sealed_pdf_dir)
        if not path.is_absolute():
            path = (PROJECT_ROOT / path).resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Devuelve instancia cacheada de Settings (usar get_settings.cache_clear() en tests)."""
    return Settings()
