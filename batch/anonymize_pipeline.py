"""
Arquitectura Lambda — Capa de Lote (`batch/anonymize_pipeline.py`).

Script independiente ejecutable por `cron` (o perfil Docker `batch`) que:
1. Lee metadatos de casos cerrados (`status == 'CLOSED'`) o tokens expirados.
2. Aplica sanitización estricta eliminando cualquier posible PII residual
   (nombres, números, calles/direcciones, textos crudos o PDFs temporales).
3. Inserta registros agregables 100% desidentificados en `ceiich_analytics`
   (solo bucket mensual YYYY-MM, municipio limpio, riesgo, tipos LGAMVLV y formato).
4. Mantiene intacta y en solo lectura (`0444`) la bóveda forense WORM.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import or_, select

from app.core.config import get_settings
from app.core.logging_security import configure_zero_pii_logging
from app.db.models import CaseMetadata, CeiichAnalytics, OneTimeToken
from app.db.session import get_session_factory, init_db

logger = logging.getLogger("ceiich.batch")

_ADDRESS_NOISE_REGEX = re.compile(
    r"\b(?:calle|av\.?|avenida|col\.?|colonia|num\.?|n[uú]mero|cp|c\.p\.|depto|interior|exterior)\b.*$",
    re.IGNORECASE,
)
_DIGITS_REGEX = re.compile(r"\d+")


def sanitize_municipality_label(raw_municipality: str) -> str:
    """
    Elimina cualquier posible dirección postal, código postal o numeración accidental,
    conservando únicamente la demarcación territorial general.
    """
    cleaned = _ADDRESS_NOISE_REGEX.sub("", raw_municipality or "")
    cleaned = _DIGITS_REGEX.sub("", cleaned)
    cleaned = re.sub(r"[,#;:/\\]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:80] if cleaned else "NO_ESPECIFICADO"


def anonymize_closed_cases(purge_transient_pdf: bool = True) -> dict[str, int]:
    """
    Ejecuta una corrida idempotente de anonimización sobre casos cerrados o expirados.
    Devuelve contadores agregados libres de PII.
    """
    settings = get_settings()
    configure_zero_pii_logging(settings.log_level)
    init_db()

    session_factory = get_session_factory()
    now_utc = datetime.now(timezone.utc)

    processed = 0
    purged_pdfs = 0

    with session_factory() as session:
        # Cerrar automáticamente casos cuyo OTP ya expiró sin ser canjeado
        expired_Cases_stmt = (
            select(CaseMetadata)
            .join(OneTimeToken, OneTimeToken.case_id == CaseMetadata.case_id)
            .where(
                CaseMetadata.status == "SEALED",
                OneTimeToken.expires_at < now_utc,
            )
        )
        for stale_case in session.scalars(expired_Cases_stmt).all():
            stale_case.status = "CLOSED"
            stale_case.closed_at = now_utc
        session.flush()

        closed_cases = list(
            session.scalars(
                select(CaseMetadata).where(or_(CaseMetadata.status == "CLOSED"))
            ).all()
        )

        for case in closed_cases:
            # Clave irreversible de deduplicación para idempotencia de cron
            dedup_hash = hashlib.sha256(
                f"CEIICH-ANALYTICS-V1:{case.case_id}:{case.sha256_hash}".encode("utf-8")
            ).hexdigest()

            already_exists = session.scalar(
                select(CeiichAnalytics).where(CeiichAnalytics.source_case_hash == dedup_hash)
            )
            if already_exists is None:
                created_dt = (
                    case.created_at
                    if case.created_at.tzinfo is not None
                    else case.created_at.replace(tzinfo=timezone.utc)
                )
                period_bucket = created_dt.strftime("%Y-%m")
                safe_muni = sanitize_municipality_label(case.municipality)

                # Validar que la lista de tipos de violencia solo contenga claves cortas de catálogo
                raw_vtypes = json.loads(case.violence_types_json or "[]")
                safe_vtypes = [
                    str(vt).strip().lower()[:32]
                    for vt in raw_vtypes
                    if isinstance(vt, str) and len(vt.strip()) <= 32
                ]

                analytics_row = CeiichAnalytics(
                    source_case_hash=dedup_hash,
                    period_bucket=period_bucket,
                    municipality=safe_muni,
                    risk_level=case.risk_level,
                    violence_types_json=json.dumps(safe_vtypes, ensure_ascii=False),
                    applicable_format=case.applicable_format,
                    emergency_triggered=bool(case.emergency_alert),
                )
                session.add(analytics_row)

            # Purgar el PDF transitorio una vez cerrado el caso (la evidencia cruda WORM permanece intacta)
            if purge_transient_pdf and case.sealed_pdf_path:
                pdf_file = Path(case.sealed_pdf_path)
                if pdf_file.is_file():
                    os.chmod(pdf_file, 0o600)
                    pdf_file.unlink()
                    purged_pdfs += 1
                case.sealed_pdf_path = None

            case.municipality = sanitize_municipality_label(case.municipality)
            case.status = "ANONYMIZED"
            processed += 1

        session.commit()

    logger.info(
        "Pipeline Batch CEIICH completado | anonymized_cases=%d | purged_transient_pdfs=%d",
        processed,
        purged_pdfs,
    )
    return {
        "anonymized_cases": processed,
        "purged_transient_pdfs": purged_pdfs,
    }


if __name__ == "__main__":
    summary = anonymize_closed_cases()
    print(json.dumps(summary))
