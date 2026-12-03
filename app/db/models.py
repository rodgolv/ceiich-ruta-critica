"""Esquema relacional SQLAlchemy 2.0: Metadatos de caso, Tokens OTP, Audit Log y Analítica CEIICH."""

from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Clase base declarativa SQLAlchemy 2.0."""


class CaseMetadata(Base):
    """
    Metadatos operativos del expediente.
    DISEÑO CERO-PII: Nunca almacena nombre, dirección exacta ni testimonio crudo.
    """

    __tablename__ = "case_metadata"

    case_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sha256_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    nom151_stamp: Mapped[str] = mapped_column(Text, nullable=False)
    immutable_vault_ref: Mapped[str] = mapped_column(String(512), nullable=False)
    sealed_pdf_path: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # Metadatos institucionales no identificables individualmente
    municipality: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    emergency_alert: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    violence_types_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    applicable_format: Mapped[str] = mapped_column(String(32), nullable=False)

    # Ciclo de vida: SEALED -> CLOSED (tras retiro OTP) -> ANONYMIZED (tras pipeline Batch)
    status: Mapped[str] = mapped_column(String(32), index=True, default="SEALED", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    otp_record: Mapped[OneTimeToken | None] = relationship(
        "OneTimeToken", back_populates="case", uselist=False, cascade="all, delete-orphan"
    )


class OneTimeToken(Base):
    """Token OTP de un solo uso almacenado exclusivamente como digest SHA-256."""

    __tablename__ = "one_time_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("case_metadata.case_id", ondelete="CASCADE"), unique=True, nullable=False
    )
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_consumed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    case: Mapped[CaseMetadata] = relationship("CaseMetadata", back_populates="otp_record")


class AuditLog(Base):
    """Bitácora inmutable de auditoría de accesos e intentos en el Portal Institucional."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True, nullable=False
    )
    authority_user: Mapped[str] = mapped_column(String(128), nullable=False)
    authority_institution: Mapped[str] = mapped_column(String(128), nullable=False)
    client_ip: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    case_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    token_hash_prefix: Mapped[str] = mapped_column(String(16), nullable=False)


class CeiichAnalytics(Base):
    """Tabla analítica desidentificada alimentada por la Capa de Lote para investigación del CEIICH."""

    __tablename__ = "ceiich_analytics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_case_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    period_bucket: Mapped[str] = mapped_column(String(7), index=True, nullable=False)  # YYYY-MM
    municipality: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    violence_types_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    applicable_format: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    emergency_triggered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    anonymized_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
