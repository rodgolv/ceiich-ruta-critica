"""
Servidor MCP Aislado 3: Directorio de Ruta Crítica y Asistencial (mcp_directorio).
Recibe ÚNICAMENTE municipality y risk_level (nunca el testimonio crudo ni PII).
"""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("mcp_directorio")

DIRECTORY_PATH = Path(__file__).resolve().parent / "care_directory.json"
VALID_RISK_LEVELS = {"bajo", "medio", "critico"}


def _normalize_text(value: str) -> str:
    no_accents = "".join(
        ch for ch in unicodedata.normalize("NFD", value.strip().lower()) if unicodedata.category(ch) != "Mn"
    )
    return no_accents


@mcp.tool()
def get_care_route(municipality: str, risk_level: str) -> dict[str, Any]:
    """
    Obtiene la ruta crítica y asistencial (Salud, Psicología, CJM y Fiscalías) según municipio
    y nivel de riesgo ('bajo', 'medio', 'critico'). Rechaza entradas largas para impedir fuga de PII.
    """
    if not isinstance(municipality, str) or len(municipality) > 100:
        raise ValueError("municipality inválido o excede 100 caracteres (posible fuga de contexto bloqueada).")
    if not isinstance(risk_level, str) or len(risk_level) > 32:
        raise ValueError("risk_level inválido.")

    norm_risk = _normalize_text(risk_level)
    if norm_risk not in VALID_RISK_LEVELS:
        norm_risk = "medio"

    norm_muni = _normalize_text(municipality)
    data = json.loads(DIRECTORY_PATH.read_text(encoding="utf-8"))
    muni_map: dict[str, Any] = data["municipalities"]

    selected_key = "default"
    for candidate_key in muni_map:
        if candidate_key != "default" and candidate_key in norm_muni:
            selected_key = candidate_key
            break
    if selected_key == "default" and ("unam" in norm_muni or "ciudad universitaria" in norm_muni or "cdmx" in norm_muni):
        selected_key = "coyoacan"

    muni_entry = muni_map[selected_key]

    if norm_risk == "critico":
        priority_banner = (
            "PRIORIDAD INMEDIATA (RIESGO CRÍTICO/FEMINICIDA): Despacho policial/médico 911, "
            "resguardo en CJM y solicitud urgente de Orden de Protección de Emergencia."
        )
        recommended_sequence = [
            "1. Resguardo inmediato y auxilio policial/médico (911 / Central Emergencias UNAM)",
            "2. Atención médica de urgencia (NOM-046-SSA2-2005)",
            "3. Ingreso a Centro de Justicia para las Mujeres (CJM) y Fiscalía (Formato F-DEN-02)",
            "4. Contención psicológica especializada",
        ]
    elif norm_risk == "medio":
        priority_banner = (
            "PRIORIDAD ALTA (RIESGO MEDIO): Acudir a CJM o Fiscalía Especializada con expediente sellado "
            "para medidas de protección preventivas y valoración médica/psicológica."
        )
        recommended_sequence = [
            "1. Valoración médica y certificación (Centro de Salud NOM-046)",
            "2. Contención psicológica y plan de seguridad",
            "3. Presentación de expediente digital sellado en CJM / Fiscalía",
        ]
    else:
        priority_banner = (
            "ATENCIÓN PREVENTIVA Y ORIENTACIÓN (RIESGO BAJO): Acompañamiento psicológico, "
            "asesoría jurídica y canalización institucional sin revictimización."
        )
        recommended_sequence = [
            "1. Orientación psicológica y plan preventivo de seguridad",
            "2. Asesoría jurídica / Instancia Municipal o Defensoría Universitaria",
            "3. Atención médica preventiva en Centro de Salud",
        ]

    return {
        "requested_municipality": municipality.strip(),
        "matched_zone": muni_entry["display_name"],
        "risk_level": norm_risk,
        "priority_banner": priority_banner,
        "recommended_sequence": recommended_sequence,
        "emergency_contacts": data["emergency_national"],
        "institutions": {
            "health_centers": muni_entry["health_centers"],
            "psychological_support": muni_entry["psychological_support"],
            "cjm": muni_entry["cjm"],
            "fiscalias": muni_entry["fiscalias"],
        },
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
