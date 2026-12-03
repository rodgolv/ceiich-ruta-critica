"""
Servidor MCP Aislado 2: Marco Jurídico LGAMVLV (mcp_marco_juridico).
Consulta el catálogo normativo local sin recibir jamás testimonios ni PII.
"""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("mcp_marco_juridico")

CATALOG_PATH = Path(__file__).resolve().parent / "lgamvlv_catalog.json"

_SYNONYMS: dict[str, str] = {
    "psicologica": "psicologica",
    "emocional": "psicologica",
    "verbal": "psicologica",
    "fisica": "fisica",
    "patrimonial": "patrimonial",
    "economica": "economica",
    "sexual": "sexual",
    "vicaria": "vicaria",
    "digital": "digital",
    "mediatica": "digital",
    "digital_mediatica": "digital",
    "cibernetica": "digital",
    "familiar": "familiar",
    "domestica": "familiar",
    "laboral": "laboral_docente",
    "docente": "laboral_docente",
    "academica": "laboral_docente",
    "laboral_docente": "laboral_docente",
    "comunitaria": "comunitaria",
    "institucional": "institucional",
    "feminicida": "feminicida",
    "extrema": "feminicida",
}


def _normalize_key(raw: str) -> str:
    stripped = "".join(
        ch for ch in unicodedata.normalize("NFD", raw.strip().lower()) if unicodedata.category(ch) != "Mn"
    )
    cleaned = stripped.replace(" ", "_").replace("-", "_")
    return _SYNONYMS.get(cleaned, cleaned)


@mcp.tool()
def get_legal_context(violence_types: list[str]) -> dict[str, Any]:
    """
    Devuelve los artículos aplicables de la LGAMVLV y determina el formato institucional
    correspondiente (F-CON-01 para vía administrativa/conciliatoria elegible o F-DEN-02 para Fiscalía).
    """
    if not isinstance(violence_types, list):
        raise ValueError("violence_types debe ser una lista de identificadores de tipos de violencia.")

    # Defensa en profundidad: rechazar cadenas largas para evitar infiltración accidental de testimonio
    for item in violence_types:
        if not isinstance(item, str) or len(item) > 64:
            raise ValueError("Cada tipo de violencia debe ser una clave corta de catálogo (máx. 64 caracteres).")

    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    catalog_types: dict[str, Any] = catalog["violence_types"]

    matched_entries: list[dict[str, Any]] = []
    requires_fiscalia = False
    seen: set[str] = set()

    for vtype in violence_types:
        norm = _normalize_key(vtype)
        if norm in catalog_types and norm not in seen:
            seen.add(norm)
            entry = catalog_types[norm]
            matched_entries.append(
                {
                    "type_key": norm,
                    "label": entry["label"],
                    "articles": entry["articles"],
                    "description": entry["description"],
                }
            )
            if entry["requires_fiscalia"]:
                requires_fiscalia = True

    # Si no hubo coincidencias exactas, encuadrar preventivamente bajo Psicologica (Art. 6 Fracc. I)
    if not matched_entries:
        fallback = catalog_types["psicologica"]
        matched_entries.append(
            {
                "type_key": "psicologica",
                "label": fallback["label"],
                "articles": fallback["articles"],
                "description": fallback["description"],
            }
        )

    format_code = "F-DEN-02" if requires_fiscalia else "F-CON-01"
    selected_format = catalog["formats"][format_code]

    return {
        "law_name": catalog["law_name"],
        "applicable_format": format_code,
        "format_details": selected_format,
        "matched_violence_types": matched_entries,
        "protection_orders": catalog["protection_orders"],
        "non_revictimization_principle": catalog["non_revictimization_principle"],
        "conciliation_prohibited": requires_fiscalia,
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
