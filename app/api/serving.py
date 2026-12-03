"""
Arquitectura Lambda — Capa de Servicio (`app/api/serving.py`).

1. Portal Institucional (`GET /api/v1/portal/expediente/{otp_token}`):
   Valida token OTP de un solo uso, registra obligatoriamente en `audit_logs`
   (usuario/autoridad, timestamp, IP, acción) y entrega el PDF sellado.
2. Dashboard CEIICH (`GET /api/v1/analytics/summary`):
   Devuelve métricas agregadas desde la tabla analítica de la Capa de Lote.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import AnalyticsSummaryResponse
from app.core.security import constant_time_hash_equals, hash_otp_token
from app.db.models import AuditLog, CaseMetadata, CeiichAnalytics, OneTimeToken
from app.db.session import get_db

logger = logging.getLogger("ceiich.serving")

router = APIRouter(prefix="/api/v1", tags=["Serving Layer - Portal Institucional y CEIICH"])


def _extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _record_audit_log(
    db: Session,
    *,
    authority_user: str,
    authority_institution: str,
    client_ip: str,
    action: str,
    case_id: str | None,
    token_hash_prefix: str,
) -> None:
    """Registra y confirma obligatoriamente la bitácora forense de acceso institucional."""
    entry = AuditLog(
        authority_user=authority_user[:128],
        authority_institution=authority_institution[:128],
        client_ip=client_ip[:64],
        action=action,
        case_id=case_id,
        token_hash_prefix=token_hash_prefix,
    )
    db.add(entry)
    db.commit()


@router.get("/portal/expediente/{otp_token}")
def redeem_case_expediente(
    otp_token: str,
    request: Request,
    x_authority_user: str = Header(
        default="AUTORIDAD_NO_ESPECIFICADA",
        alias="X-Authority-User",
        description="Identificador o cédula del servidor público receptor (MP, CJM, Médico).",
    ),
    x_authority_institution: str = Header(
        default="INSTITUCION_RECEPTORA",
        alias="X-Authority-Institution",
        description="Dependencia receptora (ej. FGJCDMX, CJM-Ecatepec, Defensoría UNAM).",
    ),
    db: Session = Depends(get_db),
) -> Response:
    """
    Canjea por ÚNICA VEZ un token OTP dinámico, escribe obligatoriamente en `audit_logs`
    y entrega el PDF sellado con el Anexo Crudo y su Hash SHA-256.
    """
    client_ip = _extract_client_ip(request)
    candidate_sha256 = hash_otp_token(otp_token)
    hash_prefix = candidate_sha256[:12]

    otp_row = db.scalar(
        select(OneTimeToken).where(OneTimeToken.token_sha256 == candidate_sha256)
    )

    if otp_row is None or not constant_time_hash_equals(otp_row.token_sha256, candidate_sha256):
        _record_audit_log(
            db,
            authority_user=x_authority_user,
            authority_institution=x_authority_institution,
            client_ip=client_ip,
            action="EXPEDIENTE_DENIED_INVALID_TOKEN",
            case_id=None,
            token_hash_prefix=hash_prefix,
        )
        logger.warning("Intento con OTP inexistente registrado en audit_log | prefix=%s", hash_prefix)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Token OTP inválido o inexistente.",
        )

    case_row = db.get(CaseMetadata, otp_row.case_id)
    now_utc = datetime.now(timezone.utc)
    expires_at = (
        otp_row.expires_at
        if otp_row.expires_at.tzinfo is not None
        else otp_row.expires_at.replace(tzinfo=timezone.utc)
    )

    if otp_row.is_consumed:
        _record_audit_log(
            db,
            authority_user=x_authority_user,
            authority_institution=x_authority_institution,
            client_ip=client_ip,
            action="EXPEDIENTE_DENIED_ALREADY_CONSUMED",
            case_id=otp_row.case_id,
            token_hash_prefix=hash_prefix,
        )
        logger.warning(
            "Rechazo por intento de reúso de OTP de un solo uso | case_id=%s",
            otp_row.case_id,
        )
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Este token OTP de un solo uso ya fue utilizado y quedó invalidado.",
        )

    if now_utc > expires_at:
        _record_audit_log(
            db,
            authority_user=x_authority_user,
            authority_institution=x_authority_institution,
            client_ip=client_ip,
            action="EXPEDIENTE_DENIED_EXPIRED_TOKEN",
            case_id=otp_row.case_id,
            token_hash_prefix=hash_prefix,
        )
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="El token OTP ha expirado.",
        )

    if case_row is None or not case_row.sealed_pdf_path or not Path(case_row.sealed_pdf_path).is_file():
        _record_audit_log(
            db,
            authority_user=x_authority_user,
            authority_institution=x_authority_institution,
            client_ip=client_ip,
            action="EXPEDIENTE_ERROR_MISSING_PDF",
            case_id=otp_row.case_id,
            token_hash_prefix=hash_prefix,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El archivo PDF sellado ya no se encuentra disponible.",
        )

    pdf_bytes = Path(case_row.sealed_pdf_path).read_bytes()

    # Invalidación atómica de un solo uso + cierre del caso para el pipeline Batch + AuditLog obligatorio
    otp_row.is_consumed = True
    otp_row.consumed_at = now_utc
    case_row.status = "CLOSED"
    case_row.closed_at = now_utc

    db.add(
        AuditLog(
            authority_user=x_authority_user[:128],
            authority_institution=x_authority_institution[:128],
            client_ip=client_ip[:64],
            action="EXPEDIENTE_DELIVERED_SINGLE_USE",
            case_id=case_row.case_id,
            token_hash_prefix=hash_prefix,
        )
    )
    db.commit()

    logger.info(
        "Expediente entregado vía Portal Institucional y token invalidado | case_id=%s | institution=%s",
        case_row.case_id,
        x_authority_institution[:64],
    )

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="expediente_{case_row.case_id}.pdf"',
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Case-SHA256": case_row.sha256_hash,
            "X-Applicable-Format": case_row.applicable_format,
        },
    )


@router.get("/analytics/summary", response_model=AnalyticsSummaryResponse)
def get_ceiich_analytics_summary(db: Session = Depends(get_db)) -> AnalyticsSummaryResponse:
    """
    Dashboard de investigación CEIICH (UNAM): consulta exclusivamente la tabla analítica
    desidentificada (`ceiich_analytics`) generada por la Capa de Lote.
    """
    rows = list(db.scalars(select(CeiichAnalytics)).all())
    total = len(rows)

    risk_counter: Counter[str] = Counter()
    vtype_counter: Counter[str] = Counter()
    muni_counter: Counter[str] = Counter()
    format_counter: Counter[str] = Counter()
    period_counter: Counter[str] = Counter()
    emergency_count = 0

    for row in rows:
        risk_counter[row.risk_level] += 1
        muni_counter[row.municipality] += 1
        format_counter[row.applicable_format] += 1
        period_counter[row.period_bucket] += 1
        if row.emergency_triggered:
            emergency_count += 1
        for vt in json.loads(row.violence_types_json or "[]"):
            vtype_counter[str(vt)] += 1

    emergency_rate = round((emergency_count / total) * 100.0, 2) if total > 0 else 0.0

    return AnalyticsSummaryResponse(
        total_anonymized_cases=total,
        emergency_alerts_count=emergency_count,
        emergency_rate_pct=emergency_rate,
        by_risk_level=dict(risk_counter),
        by_violence_type=dict(vtype_counter),
        by_municipality=dict(muni_counter),
        by_applicable_format=dict(format_counter),
        by_period_bucket=dict(period_counter),
    )
