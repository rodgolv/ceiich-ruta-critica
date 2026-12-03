"""
Proveedor de Modelo de Lenguaje (app/core/llm_provider.py).

Soporta:
1. Google Vertex AI (`langchain-google-vertexai`, `temperature=0.1`) para producción.
2. Modo determinista local (`MOCK_LLM=true`) sin credenciales de GCP, incluyendo verificación
   léxica estricta anti-alucinaciones contra el testimonio crudo original.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Callable, Literal
from pydantic import BaseModel, Field

from app.core.config import get_settings


class TriageAssessment(BaseModel):
    """Salida estructurada del nodo `triaje_riesgo`."""

    risk_level: Literal["bajo", "medio", "critico"]
    indicators: list[str] = Field(default_factory=list)
    rationale: str


class FactsExtraction(BaseModel):
    """Salida estructurada del nodo `extraccion_hechos` conforme a la LGAMVLV."""

    modo: str
    tiempo: str
    lugar: str
    violence_types: list[str] = Field(default_factory=list)
    verbatim_anchors: list[str] = Field(default_factory=list)


class HallucinationAudit(BaseModel):
    """Salida estructurada del nodo `verificacion_alucinaciones`."""

    is_grounded: bool
    inconsistencies: list[str] = Field(default_factory=list)
    verification_notes: str


# Hook opcional para inyectar fallos simulados de extracción en pruebas unitarias de reintentos
_TEST_EXTRACTION_INTERCEPTOR: Callable[[str, int], FactsExtraction | None] | None = None


def set_test_extraction_interceptor(
    interceptor: Callable[[str, int], FactsExtraction | None] | None,
) -> None:
    """Permite a `tests/test_flow.py` simular una alucinación controlada en el intento inicial."""
    global _TEST_EXTRACTION_INTERCEPTOR
    _TEST_EXTRACTION_INTERCEPTOR = interceptor


def _strip_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(ch) != "Mn"
    )


def _get_vertex_chat_model():
    """Inicializa ChatVertexAI con temperatura 0.1 estricta."""
    from langchain_google_vertexai import ChatVertexAI

    settings = get_settings()
    return ChatVertexAI(
        model_name=settings.vertex_model_name,
        project=settings.gcp_project_id,
        location=settings.gcp_location,
        temperature=settings.vertex_temperature,
        max_retries=2,
    )


# ---------------------------------------------------------------------------
# 1. Evaluación de Triaje de Riesgo
# ---------------------------------------------------------------------------
_CRITICAL_MARKERS: dict[str, str] = {
    "matar": "Amenaza explícita letal",
    "muerte": "Amenaza de muerte",
    "arma": "Presencia o uso de arma",
    "pistola": "Presencia de arma de fuego",
    "cuchillo": "Presencia de arma blanca",
    "navaja": "Presencia de arma blanca",
    "estrangul": "Intento de estrangulamiento / asfixia (predictor feminicida alto)",
    "ahorc": "Asfixia mecánica reportada",
    "asfixi": "Asfixia reportada",
    "acido": "Amenaza o agresión con sustancia corrosiva",
    "gasolina": "Amenaza de incendio / daño letal",
    "inconsciente": "Lesión física severa con pérdida de consciencia",
    "encerr": "Privación de la libertad en domicilio",
}

_MEDIUM_MARKERS: dict[str, str] = {
    "golpe": "Agresión física directa",
    "empuj": "Violencia física por empujones/jaloneos",
    "pate": "Agresión física",
    "amenaz": "Amenazas e intimidación",
    "documentos": "Retención o sustracción de documentos (violencia patrimonial)",
    "dinero": "Control o despojo de recursos económicos",
    "tarjeta": "Retención de medios económicos",
    "celular": "Control o daño a dispositivo de comunicación",
    "fotos intimas": "Violencia digital (Ley Olimpia)",
    "difundir": "Amenaza de difusión no consentida",
    "acoso": "Acoso u hostigamiento reiterado",
    "hijos": "Posible instrumentalización de hijas/hijos (violencia vicaria/familiar)",
    "abuso": "Indicador de agresión sexual o abuso de poder",
    "tocamiento": "Agresión de índole sexual",
}


def _has_affirmative_marker(normalized_text: str, marker: str) -> bool:
    """Detecta presencia afirmativa del marcador descartando negaciones explícitas como 'sin ...'."""
    if marker not in normalized_text:
        return False
    negated_pattern = re.compile(
        r"\b(?:sin|no\s+hubo|ningun[ao]?)\s+(?:[a-z]+\s+){0,4}" + re.escape(marker)
    )
    scrubbed = negated_pattern.sub("", normalized_text)
    return marker in scrubbed


def assess_risk(bounded_testimony: str) -> TriageAssessment:
    """Evalúa el nivel de riesgo ('bajo', 'medio', 'critico') sobre el segmento acotado."""
    settings = get_settings()
    if not settings.mock_llm:
        llm = _get_vertex_chat_model().with_structured_output(TriageAssessment)
        prompt = (
            "Actúa como especialista forense en valoración de riesgo de violencia de género en México (LGAMVLV). "
            "Clasifica exclusivamente con base en el texto en 'bajo', 'medio' o 'critico' (riesgo feminicida o "
            "emergencia médica/policial inmediata). No inventes hechos.\n\n"
            f"TESTIMONIO:\n{bounded_testimony}"
        )
        return llm.invoke(prompt)

    normalized = _strip_accents(bounded_testimony)
    critical_hits = [
        desc for kw, desc in _CRITICAL_MARKERS.items() if _has_affirmative_marker(normalized, kw)
    ]
    medium_hits = [
        desc for kw, desc in _MEDIUM_MARKERS.items() if _has_affirmative_marker(normalized, kw)
    ]

    if critical_hits:
        return TriageAssessment(
            risk_level="critico",
            indicators=critical_hits + medium_hits[:3],
            rationale=(
                "Se detectaron indicadores de riesgo crítico/feminicida que exigen activación "
                f"inmediata de protocolo médico/policial y Orden de Protección urgente: {', '.join(critical_hits)}."
            ),
        )
    if medium_hits:
        return TriageAssessment(
            risk_level="medio",
            indicators=medium_hits,
            rationale=(
                "Se identificaron indicadores de violencia activa que requieren canalización "
                f"prioritaria a CJM/Fiscalía y medidas preventivas: {', '.join(medium_hits)}."
            ),
        )
    return TriageAssessment(
        risk_level="bajo",
        indicators=["Relato preventivo sin marcadores letales ni lesiones agudas explícitas"],
        rationale="Nivel de riesgo inicial bajo; se recomienda orientación jurídica, apoyo psicológico y plan preventivo.",
    )


# ---------------------------------------------------------------------------
# 2. Extracción de Hechos (Modo, Tiempo, Lugar y Tipos LGAMVLV)
# ---------------------------------------------------------------------------
_TEMPORAL_REGEX = re.compile(
    r"\b((?:el\s+d[ií]a|ayer|hoy|desde\s+hace|aproximadamente\s+a\s+las)"
    r"(?:\s+[^\s.,;\n]+){1,8})",
    re.IGNORECASE,
)
_PLACE_REGEX = re.compile(
    r"\b((?:en\s+mi\s+domicilio|en\s+la\s+casa|en\s+el\s+departamento|en\s+la\s+facultad|"
    r"en\s+ciudad\s+universitaria|cerca\s+de\s+ciudad\s+universitaria|en\s+la\s+colonia|"
    r"afuera\s+de\s+la\s+colonia|en\s+la\s+oficina)"
    r"(?:\s+[^\s.,;\n]+){0,6})",
    re.IGNORECASE,
)


def extract_facts(
    bounded_testimony: str,
    municipality: str,
    retry_count: int = 0,
    hallucination_feedback: str | None = None,
) -> FactsExtraction:
    """Extrae modo, tiempo, lugar y tipos de violencia anclados estrictamente al texto."""
    if _TEST_EXTRACTION_INTERCEPTOR is not None:
        intercepted = _TEST_EXTRACTION_INTERCEPTOR(bounded_testimony, retry_count)
        if intercepted is not None:
            return intercepted

    settings = get_settings()
    if not settings.mock_llm:
        llm = _get_vertex_chat_model().with_structured_output(FactsExtraction)
        correction_note = (
            f"\nCORRECCIÓN OBLIGATORIA POR INCONSISTENCIA PREVIA: {hallucination_feedback}\n"
            if hallucination_feedback
            else ""
        )
        prompt = (
            "Extrae estrictamente del testimonio: modo, tiempo, lugar, tipos de violencia según la LGAMVLV "
            "(psicologica, fisica, patrimonial, economica, sexual, vicaria, digital, familiar, laboral_docente, "
            "comunitaria, institucional, feminicida) y citas textuales exactas (verbatim_anchors). "
            "Si tiempo o lugar no aparecen explícitamente, escribe 'NO ESPECIFICADO EN TESTIMONIO'. "
            "PROHIBIDO inferir o inventar fechas, nombres o direcciones.\n"
            f"{correction_note}\nTESTIMONIO:\n{bounded_testimony}"
        )
        return llm.invoke(prompt)

    normalized = _strip_accents(bounded_testimony)

    # Extraer oraciones literales como anclas textuales verificables
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+|\n+", bounded_testimony.strip())
        if len(s.strip()) >= 12
    ]
    if not sentences and bounded_testimony.strip():
        sentences = [bounded_testimony.strip()]
    anchors = sentences[:3]

    # Tiempo estrictamente respaldado por el texto
    time_matches = [m.group(1).strip() for m in _TEMPORAL_REGEX.finditer(bounded_testimony)]
    tiempo = "; ".join(dict.fromkeys(time_matches[:2])) if time_matches else "NO ESPECIFICADO EN TESTIMONIO"

    # Lugar estrictamente respaldado por el texto
    place_matches = [m.group(1).strip() for m in _PLACE_REGEX.finditer(bounded_testimony)]
    lugar = (
        "; ".join(dict.fromkeys(place_matches[:2]))
        if place_matches
        else "NO ESPECIFICADO EN TESTIMONIO"
    )

    # Modo construido únicamente a partir de citas literales del relato para evitar revictimización e inferencias
    modo = " | ".join(anchors[:2]) if anchors else bounded_testimony.strip()[:240]

    # Clasificación LGAMVLV determinista
    detected_types: list[str] = []
    type_rules: list[tuple[str, tuple[str, ...]]] = [
        ("psicologica", ("insult", "humill", "amenaz", "grit", "celos", "control", "miedo", "hostig")),
        ("fisica", ("golpe", "empuj", "jalone", "pate", "cuchillo", "pistola", "arma", "estrangul", "ahorc", "lesion")),
        ("patrimonial", ("documentos", "acta", "identificacion", "ine", "celular", "rompio", "quito", "llaves", "escrituras")),
        ("economica", ("dinero", "sueldo", "salario", "gasto", "pension", "tarjeta", "cuenta bancaria")),
        ("sexual", ("sexual", "violacion", "tocamiento", "obligo a tener", "abuso")),
        ("vicaria", ("quitarme a mis hijos", "no volveria a ver a mis hijos", "llevarse a los ninos", "dano a mis hijos")),
        ("digital", ("fotos intimas", "video intimo", "redes sociales", "whatsapp", "difundir")),
        ("familiar", ("esposo", "pareja", "ex pareja", "expareja", "concubino", "novio", "domicilio conyugal")),
        ("laboral_docente", ("jefe", "profesor", "docente", "oficina", "trabajo", "calificacion", "tesis", "facultad")),
        ("feminicida", ("matar", "muerte", "estrangul", "ahorc", "pistola", "cuchillo", "acido", "gasolina")),
    ]
    for type_key, keywords in type_rules:
        if any(_has_affirmative_marker(normalized, kw) for kw in keywords):
            detected_types.append(type_key)

    if not detected_types:
        detected_types.append("psicologica")

    return FactsExtraction(
        modo=modo,
        tiempo=tiempo,
        lugar=lugar,
        violence_types=detected_types,
        verbatim_anchors=anchors,
    )


# ---------------------------------------------------------------------------
# 3. Verificación Estricta Anti-Alucinaciones
# ---------------------------------------------------------------------------
def _collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def verify_hallucinations(raw_testimony: str, extracted: FactsExtraction) -> HallucinationAudit:
    """
    Valida que todos los hechos extraídos (anclas literales, cifras, años, horas y fragmentos)
    estén estrictamente respaldados por `raw_testimony`.
    """
    normalized_raw = _collapse_ws(raw_testimony)
    raw_numbers = set(re.findall(r"\b\d+\b", raw_testimony))
    inconsistencies: list[str] = []

    # 1. Toda cita en verbatim_anchors debe ser subcadena exacta del testimonio original
    for anchor in extracted.verbatim_anchors:
        if _collapse_ws(anchor) not in normalized_raw:
            inconsistencies.append(
                f"Cita textual no encontrada en el testimonio crudo: '{anchor[:80]}'"
            )

    # 2. Cualquier cifra numérica (fechas, horas, montos, edades) en modo/tiempo/lugar debe existir en el original
    for field_name, field_val in (
        ("modo", extracted.modo),
        ("tiempo", extracted.tiempo),
        ("lugar", extracted.lugar),
    ):
        if field_val == "NO ESPECIFICADO EN TESTIMONIO":
            continue
        extracted_numbers = set(re.findall(r"\b\d+\b", field_val))
        invented_numbers = extracted_numbers - raw_numbers
        if invented_numbers:
            inconsistencies.append(
                f"El campo '{field_name}' contiene datos numéricos/fechas no respaldados por el texto original: {sorted(invented_numbers)}"
            )

    # 3. Si tiempo o lugar afirman detalles específicos, sus tokens sustantivos (>=5 letras) deben tener respaldo
    raw_words = set(re.findall(r"[a-záéíóúñü]{5,}", normalized_raw))
    for field_name, field_val in (("tiempo", extracted.tiempo), ("lugar", extracted.lugar)):
        if field_val == "NO ESPECIFICADO EN TESTIMONIO":
            continue
        candidate_words = set(re.findall(r"[a-záéíóúñü]{5,}", field_val.lower()))
        if candidate_words and not candidate_words.issubset(raw_words):
            unbacked = sorted(candidate_words - raw_words)
            inconsistencies.append(
                f"El campo '{field_name}' introduce términos ausentes en el testimonio crudo: {unbacked}"
            )

    settings = get_settings()
    if not settings.mock_llm and not inconsistencies:
        llm = _get_vertex_chat_model().with_structured_output(HallucinationAudit)
        prompt = (
            "Audita si los hechos extraídos están 100% respaldados por el testimonio original sin suposiciones.\n\n"
            f"TESTIMONIO ORIGINAL:\n{raw_testimony}\n\n"
            f"HECHOS EXTRAÍDOS:\n{extracted.model_dump_json(indent=2)}"
        )
        return llm.invoke(prompt)

    if inconsistencies:
        return HallucinationAudit(
            is_grounded=False,
            inconsistencies=inconsistencies,
            verification_notes="Se detectaron afirmaciones o citas sin sustento literal en el testimonio crudo.",
        )

    return HallucinationAudit(
        is_grounded=True,
        inconsistencies=[],
        verification_notes="Verificación determinista aprobada: 100% de anclas, cifras y circunstancias constan en el testimonio sellado.",
    )
