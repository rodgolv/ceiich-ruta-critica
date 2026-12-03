"""Filtro estricto Cero-PII para todos los loggers del sistema (FastAPI, LangGraph, SQLAlchemy)."""

from __future__ import annotations

import logging
import re
from typing import Any

# Expresiones regulares para redacción defensiva en caso de trazas accidentales
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Tokens OTP en rutas del portal institucional
    (re.compile(r"(/portal/expediente/)[A-Za-z0-9_\-]{8,}"), r"\1[REDACTED_OTP]"),
    # CURP mexicana
    (re.compile(r"\b[A-Z]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]\d\b", re.IGNORECASE), "[REDACTED_CURP]"),
    # RFC mexicano
    (re.compile(r"\b[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}\b", re.IGNORECASE), "[REDACTED_RFC]"),
    # Correos electrónicos
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    # Teléfonos de 10+ dígitos (con o sin prefijo +52, espacios o guiones)
    (re.compile(r"(?<!\w)(?:\+?52[\s\-]?)?(?:\(?\d{2,3}\)?[\s\-]?)\d{3,4}[\s\-]?\d{4}(?!\w)"), "[REDACTED_PHONE]"),
]

# Llaves prohibidas que nunca deben volcarse en ningún log estructurado o representación dict
FORBIDDEN_LOG_KEYS: frozenset[str] = frozenset(
    {
        "raw_testimony",
        "testimony",
        "texto_crudo",
        "otp_token",
        "extracted_facts",
        "qr_code_base64",
    }
)

_FORBIDDEN_KEY_REGEX = re.compile(
    r"(['\"]?(?:" + "|".join(FORBIDDEN_LOG_KEYS) + r")['\"]?\s*[:=]\s*)(['\"].*?['\"]|\{.*?\}|\[.*?\])",
    re.IGNORECASE | re.DOTALL,
)


def scrub_sensitive_text(value: str) -> str:
    """Limpia cualquier patrón de PII, OTP o llaves sensibles de una cadena de log."""
    sanitized = _FORBIDDEN_KEY_REGEX.sub(r"\1'[REDACTED_SENSITIVE_FIELD]'", value)
    for pattern, replacement in _PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def _sanitize_mapping(obj: Any) -> Any:
    """Oculta recursivamente valores de llaves sensibles en diccionarios."""
    if isinstance(obj, dict):
        return {
            k: ("[REDACTED_SENSITIVE_FIELD]" if str(k).lower() in FORBIDDEN_LOG_KEYS else _sanitize_mapping(v))
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [_sanitize_mapping(item) for item in obj]
    if isinstance(obj, str):
        return scrub_sensitive_text(obj)
    return obj


class ZeroPIILogFilter(logging.Filter):
    """Intercepta todo LogRecord antes de llegar a consola o disco y elimina PII/testimonios."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = (
                _sanitize_mapping(record.args)
                if isinstance(record.args, dict)
                else tuple(_sanitize_mapping(a) for a in record.args)
            )
        rendered = record.getMessage()
        record.msg = scrub_sensitive_text(rendered)
        record.args = ()
        return True


def configure_zero_pii_logging(level: str = "INFO") -> logging.Logger:
    """Configura logging global endurecido y adjunta ZeroPIILogFilter a subsistemas críticos."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    pii_filter = ZeroPIILogFilter()

    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)

    if not root_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        )
        root_logger.addHandler(handler)

    for handler in root_logger.handlers:
        if not any(isinstance(f, ZeroPIILogFilter) for f in handler.filters):
            handler.addFilter(pii_filter)

    target_loggers = [
        "ceiich",
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
        "fastapi",
        "sqlalchemy",
        "sqlalchemy.engine",
        "langgraph",
        "httpx",
        "httpx2",
        "mcp",
    ]
    for logger_name in target_loggers:
        lg = logging.getLogger(logger_name)
        if not any(isinstance(f, ZeroPIILogFilter) for f in lg.filters):
            lg.addFilter(pii_filter)
        for h in lg.handlers:
            if not any(isinstance(f, ZeroPIILogFilter) for f in h.filters):
                h.addFilter(pii_filter)

    # Silenciar trazas verbosas de motores SQL y clientes HTTP
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)

    app_logger = logging.getLogger("ceiich")
    app_logger.setLevel(numeric_level)
    return app_logger
