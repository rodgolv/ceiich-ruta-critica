"""Contratos Pydantic v2 estrictos para la API de Velocidad y de Servicio."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class CaseIngestRequest(BaseModel):
    """
    Carga efímera enviada desde el dispositivo seguro.
    No exige nombre, domicilio exacto ni datos identificables de la usuaria.
    """

    model_config = ConfigDict(str_strip_whitespace=False, extra="forbid")

    raw_testimony: str = Field(
        ...,
        min_length=20,
        max_length=25000,
        description="Relato libre original íntegro (se preserva byte por byte para el hash SHA-256).",
    )
    municipality: str = Field(
        default="Coyoacán",
        min_length=2,
        max_length=80,
        description="Municipio o alcaldía de referencia para la ruta asistencial.",
    )


class CaseIngestResponse(BaseModel):
    """
    Respuesta mínima efímera de la Capa de Velocidad.
    Contiene exclusivamente el token/QR de un solo uso y sellos de custodia (cero narrativa).
    """

    case_id: str
    otp_token: str
    qr_code_base64: str
    portal_redeem_url: str
    expires_at: datetime
    sha256_hash: str
    risk_level: Literal["bajo", "medio", "critico"]
    emergency_alert: bool
    applicable_format: str


class AnalyticsSummaryResponse(BaseModel):
    """Métricas agregadas y 100% anonimizadas para investigadores del CEIICH (UNAM)."""

    total_anonymized_cases: int
    emergency_alerts_count: int
    emergency_rate_pct: float
    by_risk_level: dict[str, int]
    by_violence_type: dict[str, int]
    by_municipality: dict[str, int]
    by_applicable_format: dict[str, int]
    by_period_bucket: dict[str, int]
