"""
Arquitectura Lambda — Capa de Velocidad (`app/api/speed.py`).

Recibe la captura efímera (`POST /api/v1/cases/ingest`), ejecuta el grafo determinista
LangGraph en memoria, registra únicamente metadatos sin PII + hash del OTP y devuelve
el token/QR de un solo uso con cabeceras estrictas anti-caché.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.schemas import CaseIngestRequest, CaseIngestResponse
from app.db.models import CaseMetadata, OneTimeToken
from app.db.session import get_db
from app.graph.workflow import case_workflow

logger = logging.getLogger("ceiich.speed")

router = APIRouter(prefix="/api/v1/cases", tags=["Speed Layer - Captura Efímera"])

NO_STORE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
    "X-Content-Type-Options": "nosniff",
}


@router.post(
    "/ingest",
    response_model=CaseIngestResponse,
    status_code=status.HTTP_201_CREATED,
)
def ingest_case(
    payload: CaseIngestRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> CaseIngestResponse:
    """
    Procesa un testimonio en memoria sin persistir PII en base de datos ni caché de cliente.
    Devuelve únicamente el token OTP de un solo uso, el QR dinámico y el sello SHA-256.
    """
    for header_name, header_val in NO_STORE_HEADERS.items():
        response.headers[header_name] = header_val

    case_id = f"CEIICH-{uuid.uuid4().hex[:12].upper()}"

    try:
        final_state = case_workflow.invoke(
            {
                "case_id": case_id,
                "raw_testimony": payload.raw_testimony,
                "municipality": payload.municipality.strip(),
            }
        )
    except FileExistsError as exc:
        logger.warning("Rechazo por inmutabilidad WORM (evidencia duplicada) | case_id=%s", case_id)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    expires_at = datetime.fromisoformat(final_state["otp_expires_at"])

    # Persistir exclusivamente metadatos institucionales (CERO testimonio, CERO nombres)
    case_meta = CaseMetadata(
        case_id=case_id,
        sha256_hash=final_state["sha256_hash"],
        nom151_stamp=json.dumps(final_state["nom151_stamp"], ensure_ascii=False),
        immutable_vault_ref=final_state["immutable_vault_ref"],
        sealed_pdf_path=final_state["sealed_pdf_path"],
        municipality=payload.municipality.strip(),
        risk_level=final_state["risk_level"],
        emergency_alert=bool(final_state["emergency_alert"]),
        violence_types_json=json.dumps(final_state.get("violence_types", []), ensure_ascii=False),
        applicable_format=final_state["applicable_format"],
        status="SEALED",
    )
    otp_entry = OneTimeToken(
        case_id=case_id,
        token_sha256=final_state["otp_token_sha256"],
        expires_at=expires_at,
        is_consumed=False,
    )

    try:
        db.add(case_meta)
        db.add(otp_entry)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El hash de custodia ya se encuentra registrado en el sistema.",
        ) from exc

    logger.info(
        "Expediente sellado exitosamente en Capa de Velocidad | case_id=%s | risk=%s | format=%s",
        case_id,
        final_state["risk_level"],
        final_state["applicable_format"],
    )

    return CaseIngestResponse(
        case_id=case_id,
        otp_token=final_state["otp_token"],
        qr_code_base64=final_state["qr_code_base64"],
        portal_redeem_url=final_state["portal_url"],
        expires_at=expires_at,
        sha256_hash=final_state["sha256_hash"],
        risk_level=final_state["risk_level"],
        emergency_alert=bool(final_state["emergency_alert"]),
        applicable_format=final_state["applicable_format"],
    )
