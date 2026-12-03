"""Utilidades criptográficas para tokens OTP de un solo uso y generación de QR dinámico en memoria."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import secrets
import qrcode
from qrcode.constants import ERROR_CORRECT_H


def hash_otp_token(raw_token: str) -> str:
    """Calcula el digest SHA-256 hexadecimal de un token OTP (nunca guardar el token en claro)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_single_use_otp() -> tuple[str, str]:
    """Genera un token criptográficamente seguro de 256 bits de entropía y su hash SHA-256."""
    raw_token = secrets.token_urlsafe(32)
    return raw_token, hash_otp_token(raw_token)


def constant_time_hash_equals(hash_a: str, hash_b: str) -> bool:
    """Comparación en tiempo constante resistente a ataques de temporización."""
    return hmac.compare_digest(hash_a.encode("ascii"), hash_b.encode("ascii"))


def generate_qr_base64(target_url: str) -> str:
    """Genera un código QR PNG en memoria (sin tocar disco) codificado en Base64."""
    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_H,
        box_size=8,
        border=2,
    )
    qr.add_data(target_url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")
