"""
Servidor MCP Aislado 1: Custodia Digital e Inmutabilidad (mcp_custodia).
Único componente autorizado para calcular el sello criptográfico y escribir
en la bóveda inmutable WORM (solo lectura 0444) con stub NOM-151-SCFI-2016.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("mcp_custodia")


def _resolve_vault_dir() -> Path:
    raw_dir = os.environ.get("IMMUTABLE_VAULT_DIR", "./storage/immutable_vault")
    vault_path = Path(raw_dir).resolve()
    vault_path.mkdir(parents=True, exist_ok=True)
    return vault_path


def _build_nom151_stub(hash_sha256: str) -> dict[str, Any]:
    """Construye sobre de constancia de conservación preparado para PSC acreditado NOM-151-SCFI-2016."""
    tsa_authority = os.environ.get("NOM151_TSA_AUTHORITY", "PSC-UNAM-STUB-NOM-151-SCFI-2016")
    now_utc = datetime.now(timezone.utc).isoformat()
    serial_hex = uuid.uuid4().hex.upper()
    return {
        "standard": "NOM-151-SCFI-2016",
        "rfc": "RFC-3161-TSP-STUB",
        "policy_oid": "2.16.484.101.151.2016.1",
        "tsa_authority": tsa_authority,
        "serial_number": serial_hex,
        "gen_time_utc": now_utc,
        "message_imprint": {
            "hash_algorithm": "SHA-256",
            "hashed_message": hash_sha256,
        },
        "status": "STUB_READY_FOR_PSC_SIGNATURE",
    }


@mcp.tool()
def hash_evidence(text: str) -> dict[str, Any]:
    """
    Calcula el hash SHA-256 exacto del testimonio crudo en UTF-8 sin mutarlo.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("El testimonio crudo no puede estar vacío para generar cadena de custodia.")

    raw_bytes = text.encode("utf-8")
    digest = hashlib.sha256(raw_bytes).hexdigest()
    return {
        "sha256_hash": digest,
        "byte_length": len(raw_bytes),
        "encoding": "utf-8",
        "algorithm": "SHA-256",
    }


@mcp.tool()
def store_immutable_evidence(text: str, hash_sha256: str) -> dict[str, Any]:
    """
    Almacena el testimonio crudo original en modo WORM (creación exclusiva + chmod 0444 solo lectura)
    y emite constancia stub NOM-151-SCFI-2016. Nunca sobrescribe un archivo existente.
    """
    if not text or not hash_sha256:
        raise ValueError("Se requieren tanto el texto íntegro como su hash SHA-256.")

    raw_bytes = text.encode("utf-8")
    computed_hash = hashlib.sha256(raw_bytes).hexdigest()
    if computed_hash != hash_sha256.lower():
        raise ValueError(
            "Ruptura de cadena de custodia: el hash SHA-256 proporcionado no coincide con el texto recibido."
        )

    vault_dir = _resolve_vault_dir()
    evidence_path = vault_dir / f"{computed_hash}.evidence"
    nom151_path = vault_dir / f"{computed_hash}.nom151.json"

    # Regla estricta de inmutabilidad: creación exclusiva a nivel de descriptor POSIX (O_CREAT | O_EXCL)
    if evidence_path.exists():
        raise FileExistsError(
            f"Violación de inmutabilidad WORM: la evidencia {computed_hash[:12]}... ya fue sellada y no puede sobrescribirse."
        )

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(str(evidence_path), flags, 0o444)
    try:
        os.write(fd, raw_bytes)
        os.fsync(fd)
    finally:
        os.close(fd)

    # Forzar permisos estrictos de solo lectura (r--r--r--) ignorando umask del proceso
    os.chmod(evidence_path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)

    # Verificar integridad post-escritura desde disco
    persisted_hash = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
    if persisted_hash != computed_hash:
        raise RuntimeError("Error crítico de integridad post-escritura en bóveda inmutable.")

    nom151_envelope = _build_nom151_stub(computed_hash)
    nom151_bytes = json.dumps(nom151_envelope, ensure_ascii=False, indent=2).encode("utf-8")

    fd_nom = os.open(str(nom151_path), flags, 0o444)
    try:
        os.write(fd_nom, nom151_bytes)
        os.fsync(fd_nom)
    finally:
        os.close(fd_nom)
    os.chmod(nom151_path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)

    return {
        "stored": True,
        "immutable": True,
        "permissions_octal": "0444",
        "vault_uri": str(evidence_path),
        "nom151_uri": str(nom151_path),
        "sha256_hash": computed_hash,
        "nom151_stamp": nom151_envelope,
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
