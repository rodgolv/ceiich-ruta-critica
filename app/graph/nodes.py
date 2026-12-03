"""
Implementación de los nodos deterministas del StateGraph (app/graph/nodes.py).

Reglas de seguridad aplicadas en cada nodo:
1. `ContextWindowManager.slice_state_for_node` filtra llaves antes de ejecutar lógica.
2. Cero acceso directo a archivos de evidencia o catálogos: todo cruza por `call_mcp_tool`.
3. Cero PII en logs: solo se registra `case_id` y el estado técnico del nodo.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import get_settings
from app.core.context_manager import ContextWindowManager
from app.core.llm_provider import (
    FactsExtraction,
    assess_risk,
    extract_facts,
    verify_hallucinations,
)
from app.core.security import generate_qr_base64, generate_single_use_otp
from app.graph.mcp_bridge import call_mcp_tool
from app.graph.state import CaseState
from app.services.pdf_generator import generate_case_pdf

logger = logging.getLogger("ceiich.graph")


def ingesta_sellado(state: CaseState) -> dict[str, Any]:
    """
    Nodo 1: Recibe testimonio crudo e invoca `mcp_custodia` para calcular SHA-256
    y sellar la evidencia original intacta en bóveda WORM ANTES de invocar cualquier LLM.
    """
    view = ContextWindowManager.slice_state_for_node("ingesta_sellado", state)
    case_id = view["case_id"]
    raw_testimony = view["raw_testimony"]

    hash_resp = call_mcp_tool(
        caller_node="ingesta_sellado",
        server_name="mcp_custodia",
        tool_name="hash_evidence",
        arguments={"text": raw_testimony},
    )
    sha256_hash = hash_resp["sha256_hash"]

    vault_resp = call_mcp_tool(
        caller_node="ingesta_sellado",
        server_name="mcp_custodia",
        tool_name="store_immutable_evidence",
        arguments={"text": raw_testimony, "hash_sha256": sha256_hash},
    )

    logger.info("Nodo ingesta_sellado completado | case_id=%s | hash_prefix=%s", case_id, sha256_hash[:12])
    return {
        "sha256_hash": sha256_hash,
        "nom151_stamp": vault_resp["nom151_stamp"],
        "immutable_vault_ref": vault_resp["vault_uri"],
        "retry_count": 0,
        "execution_path": ["ingesta_sellado"],
    }


def triaje_riesgo(state: CaseState) -> dict[str, Any]:
    """
    Nodo 2: Evalúa el nivel de riesgo ('bajo', 'medio', 'critico') respetando presupuesto de tokens.
    """
    view = ContextWindowManager.slice_state_for_node("triaje_riesgo", state)
    case_id = view["case_id"]

    bounded_text, budget_meta = ContextWindowManager.enforce_prompt_budget(
        "triaje_riesgo", view["raw_testimony"]
    )
    triage = assess_risk(bounded_text)

    logger.info(
        "Nodo triaje_riesgo completado | case_id=%s | risk_level=%s",
        case_id,
        triage.risk_level,
    )
    return {
        "risk_level": triage.risk_level,
        "triage_rationale": triage.rationale,
        "emergency_alert": triage.risk_level == "critico",
        "execution_path": ["triaje_riesgo"],
        "token_budget_audit": [{"node": "triaje_riesgo", **budget_meta}],
    }


def protocolo_emergencia(state: CaseState) -> dict[str, Any]:
    """
    Nodo condicional de emergencia crítica/feminicida: activa alerta médica/policial inmediata
    y consulta `mcp_directorio` pasando ÚNICAMENTE municipio y nivel de riesgo (cero testimonio).
    """
    view = ContextWindowManager.slice_state_for_node("protocolo_emergencia", state)
    case_id = view["case_id"]
    municipality = view["municipality"]

    care_route = call_mcp_tool(
        caller_node="protocolo_emergencia",
        server_name="mcp_directorio",
        tool_name="get_care_route",
        arguments={"municipality": municipality, "risk_level": "critico"},
    )

    protocol_payload = {
        "immediate_dispatch_required": True,
        "alert_type": "EMERGENCIA_MEDICA_POLICIAL_FEMINICIDA",
        "activated_at_utc": datetime.now(timezone.utc).isoformat(),
        "emergency_contacts": care_route.get("emergency_contacts", {}),
        "legal_mandate": "Orden de Protección de Emergencia Inmediata (Arts. 27-34 Ter LGAMVLV)",
    }

    logger.warning(
        "Nodo protocolo_emergencia ACTIVADO | case_id=%s | alert=EMERGENCIA_MEDICA_POLICIAL",
        case_id,
    )
    return {
        "emergency_alert": True,
        "emergency_protocol": protocol_payload,
        "care_route": care_route,
        "execution_path": ["protocolo_emergencia"],
    }


def extraccion_hechos(state: CaseState) -> dict[str, Any]:
    """
    Nodo 3: Extrae modo, tiempo, lugar y tipos de violencia LGAMVLV.
    Consulta `mcp_marco_juridico` (solo violence_types) y `mcp_directorio` (solo municipality y risk_level).
    """
    view = ContextWindowManager.slice_state_for_node("extraccion_hechos", state)
    case_id = view["case_id"]
    municipality = view["municipality"]
    risk_level = view["risk_level"]
    retry_count = view.get("retry_count", 0)
    feedback = view.get("hallucination_feedback")

    bounded_text, budget_meta = ContextWindowManager.enforce_prompt_budget(
        "extraccion_hechos", view["raw_testimony"]
    )

    extraction = extract_facts(
        bounded_testimony=bounded_text,
        municipality=municipality,
        retry_count=retry_count,
        hallucination_feedback=feedback,
    )

    # Invocar servidor MCP aislado de marco jurídico (únicamente recibe violence_types)
    legal_context = call_mcp_tool(
        caller_node="extraccion_hechos",
        server_name="mcp_marco_juridico",
        tool_name="get_legal_context",
        arguments={"violence_types": extraction.violence_types},
    )

    # Si el riesgo es crítico, forzar formato penal F-DEN-02 (prohibida cualquier conciliación municipal)
    if risk_level == "critico" and legal_context.get("applicable_format") != "F-DEN-02":
        legal_context["applicable_format"] = "F-DEN-02"
        legal_context["conciliation_prohibited"] = True

    # Invocar servidor MCP aislado de directorio (únicamente recibe municipality y risk_level)
    care_route = call_mcp_tool(
        caller_node="extraccion_hechos",
        server_name="mcp_directorio",
        tool_name="get_care_route",
        arguments={"municipality": municipality, "risk_level": risk_level},
    )

    logger.info(
        "Nodo extraccion_hechos completado | case_id=%s | retry=%d | format=%s",
        case_id,
        retry_count,
        legal_context["applicable_format"],
    )
    return {
        "extracted_facts": extraction.model_dump(),
        "violence_types": extraction.violence_types,
        "legal_context": legal_context,
        "applicable_format": legal_context["applicable_format"],
        "care_route": care_route,
        "execution_path": ["extraccion_hechos"],
        "token_budget_audit": [{"node": "extraccion_hechos", "retry": retry_count, **budget_meta}],
    }


def verificacion_alucinaciones(state: CaseState) -> dict[str, Any]:
    """
    Nodo 4: Verifica que cada hecho extraído esté estrictamente respaldado por el testimonio crudo.
    Si detecta inconsistencias, incrementa `retry_count` y devuelve retroalimentación específica.
    """
    view = ContextWindowManager.slice_state_for_node("verificacion_alucinaciones", state)
    case_id = view["case_id"]
    current_retry = view.get("retry_count", 0)

    bounded_raw, budget_meta = ContextWindowManager.enforce_prompt_budget(
        "verificacion_alucinaciones", view["raw_testimony"]
    )
    facts_model = FactsExtraction.model_validate(view["extracted_facts"])
    audit = verify_hallucinations(raw_testimony=bounded_raw, extracted=facts_model)

    if audit.is_grounded:
        logger.info(
            "Nodo verificacion_alucinaciones APROBADO | case_id=%s | retries_used=%d",
            case_id,
            current_retry,
        )
        return {
            "hallucination_verified": True,
            "hallucination_feedback": None,
            "hallucination_notes": audit.verification_notes,
            "execution_path": ["verificacion_alucinaciones"],
            "token_budget_audit": [{"node": "verificacion_alucinaciones", **budget_meta}],
        }

    next_retry = current_retry + 1
    feedback_str = " ; ".join(audit.inconsistencies)
    logger.warning(
        "Nodo verificacion_alucinaciones detectó inconsistencias | case_id=%s | next_retry=%d",
        case_id,
        next_retry,
    )
    return {
        "hallucination_verified": False,
        "retry_count": next_retry,
        "hallucination_feedback": feedback_str,
        "hallucination_notes": (
            f"{audit.verification_notes} (Advertencia: tras agotar reintentos prevalece exclusivamente el Anexo Crudo)."
        ),
        "execution_path": ["verificacion_alucinaciones"],
        "token_budget_audit": [{"node": "verificacion_alucinaciones", **budget_meta}],
    }


def empaquetado_qr(state: CaseState) -> dict[str, Any]:
    """
    Nodo 5: Genera el PDF sellado (Relatoría + LGAMVLV + Ruta + Anexo Crudo Obligatorio + SHA-256)
    y emite token OTP criptográfico de un solo uso junto con su código QR dinámico.
    """
    view = ContextWindowManager.slice_state_for_node("empaquetado_qr", state)
    settings = get_settings()
    case_id = view["case_id"]

    pdf_path = generate_case_pdf(
        output_dir=settings.resolved_pdf_dir,
        case_id=case_id,
        raw_testimony=view["raw_testimony"],
        sha256_hash=view["sha256_hash"],
        nom151_stamp=view["nom151_stamp"],
        municipality=view["municipality"],
        risk_level=view["risk_level"],
        emergency_alert=bool(view.get("emergency_alert", False)),
        triage_rationale=view.get("triage_rationale", ""),
        extracted_facts=view["extracted_facts"],
        legal_context=view["legal_context"],
        care_route=view["care_route"],
        hallucination_verified=bool(view.get("hallucination_verified", False)),
        hallucination_notes=view.get("hallucination_notes", ""),
    )

    raw_otp, otp_sha256 = generate_single_use_otp()
    expires_dt = datetime.now(timezone.utc) + timedelta(minutes=settings.otp_ttl_minutes)
    portal_url = f"{settings.portal_base_url.rstrip('/')}/{raw_otp}"
    qr_b64 = generate_qr_base64(portal_url)

    logger.info("Nodo empaquetado_qr completado | case_id=%s | otp_hash_prefix=%s", case_id, otp_sha256[:12])
    return {
        "sealed_pdf_path": str(pdf_path),
        "otp_token": raw_otp,
        "otp_token_sha256": otp_sha256,
        "otp_expires_at": expires_dt.isoformat(),
        "portal_url": portal_url,
        "qr_code_base64": qr_b64,
        "execution_path": ["empaquetado_qr"],
    }
