"""
Definición tipada del estado del caso para LangGraph (`CaseState`).
Regla estricta: NO existe llave `messages` ni historial conversacional acumulativo.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, Literal, TypedDict


class CaseState(TypedDict, total=False):
    """Estado determinista tipado compartido bajo proyección estricta entre nodos."""

    # Entrada efímera inicial
    case_id: str
    raw_testimony: str
    municipality: str

    # 1. Custodia Digital e Inmutabilidad (mcp_custodia)
    sha256_hash: str
    nom151_stamp: dict[str, Any]
    immutable_vault_ref: str

    # 2. Triaje de Riesgo y Alerta de Emergencia
    risk_level: Literal["bajo", "medio", "critico"]
    triage_rationale: str
    emergency_alert: bool
    emergency_protocol: dict[str, Any]

    # 3. Extracción de Hechos + Marco Jurídico + Directorio
    extracted_facts: dict[str, Any]
    violence_types: list[str]
    legal_context: dict[str, Any]
    applicable_format: str
    care_route: dict[str, Any]

    # 4. Control Anti-Alucinaciones (bucle acotado máx. 2 reintentos)
    hallucination_verified: bool
    hallucination_feedback: str | None
    hallucination_notes: str
    retry_count: int

    # 5. Empaquetado PDF y Token OTP / QR de un solo uso
    sealed_pdf_path: str
    otp_token: str
    otp_token_sha256: str
    otp_expires_at: str
    portal_url: str
    qr_code_base64: str

    # Telemetría estructural (cero PII: solo nombres de nodos y contadores de tokens)
    execution_path: Annotated[list[str], operator.add]
    token_budget_audit: Annotated[list[dict[str, Any]], operator.add]
