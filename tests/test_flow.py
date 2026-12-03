"""
Prueba Integral End-to-End (`tests/test_flow.py`) — Proyecto CEIICH (UNAM).

Verifica con casos sintéticos 100% ficticios las 4 piezas de arquitectura y reglas de seguridad:
1. Sellado SHA-256 + Inmutabilidad WORM (0444) + Stub NOM-151 vía `mcp_custodia` antes del LLM.
2. Triaje condicional de emergencia (`critico` -> `protocolo_emergencia`) y formatos `F-DEN-02` / `F-CON-01`.
3. Aislamiento MCP y Gestión de Ventana de Contexto (State Slicing sin `messages` ni fuga de testimonio).
4. Bucle anti-alucinaciones (`verificacion_alucinaciones` -> `extraccion_hechos`, máximo 2 reintentos).
5. Arquitectura Lambda completa: Speed (`ingest`) -> Serving (`portal/expediente` un solo uso + `audit_log`)
   -> Batch (`anonymize_pipeline`) -> Analytics (`analytics/summary`) + Cero PII en logs.
"""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import os
import stat
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import select

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import get_settings
from app.core.context_manager import ContextPolicyViolationError, ContextWindowManager
from app.core.llm_provider import FactsExtraction, set_test_extraction_interceptor
from app.core.logging_security import configure_zero_pii_logging
from app.db.models import AuditLog, CaseMetadata, CeiichAnalytics, OneTimeToken
from app.db.session import get_session_factory, init_db
from app.graph.mcp_bridge import (
    call_mcp_tool,
    clear_mcp_telemetry_trace,
    get_mcp_telemetry_trace,
)
from app.graph.workflow import case_workflow
from app.main import create_app
from batch.anonymize_pipeline import anonymize_closed_cases

# Caso sintético 100% ficticio con marcadores de PII simulados para auditar Cero-PII en logs
SYNTHETIC_CRITICAL_TESTIMONY = (
    "Mi nombre ficticio de prueba es Mariana López Hernández, mi CURP simulada es "
    "LOHM940512MDFRPN09 y mi teléfono de prueba es 55-1234-5678. "
    "El día 18 de noviembre de 2026 en mi domicilio ubicado cerca de Ciudad Universitaria, "
    "mi expareja entró gritando insultos, me quitó mis documentos personales y mi celular, "
    "me empujó contra la pared, intentó estrangularme con ambas manos y me amenazó de muerte "
    "diciendo que sacaría un cuchillo si pedía ayuda."
)

SYNTHETIC_LOW_RISK_TESTIMONY = (
    "El día 20 de noviembre de 2026 afuera de la colonia en un espacio vecinal comunitario "
    "una persona desconocida profirió expresiones de marginación verbal y exclusión en la fila "
    "de un trámite vecinal sin contacto físico ni amenazas posteriores."
)


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Configura base SQLite y carpetas WORM/PDF efímeras por test."""
    vault_dir = tmp_path / "immutable_vault"
    pdf_dir = tmp_path / "sealed_pdfs"
    db_file = tmp_path / "test_ceiich.db"

    monkeypatch.setenv("MOCK_LLM", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("IMMUTABLE_VAULT_DIR", str(vault_dir))
    monkeypatch.setenv("SEALED_PDF_DIR", str(pdf_dir))
    monkeypatch.setenv("OTP_TTL_MINUTES", "60")

    get_settings.cache_clear()
    clear_mcp_telemetry_trace()
    set_test_extraction_interceptor(None)
    init_db()

    yield {
        "vault_dir": vault_dir,
        "pdf_dir": pdf_dir,
        "db_file": db_file,
    }

    set_test_extraction_interceptor(None)
    get_settings.cache_clear()


def test_end_to_end_lambda_custody_and_zero_pii(isolated_env: dict[str, Path]) -> None:
    """Verifica el flujo completo Speed -> MCP -> LangGraph -> Portal OTP -> AuditLog -> Batch -> Analytics."""
    # Capturar todos los logs emitidos durante el flujo completo para auditar Cero-PII
    log_stream = io.StringIO()
    stream_handler = logging.StreamHandler(log_stream)
    root_logger = logging.getLogger()
    root_logger.addHandler(stream_handler)
    configure_zero_pii_logging("INFO")

    try:
        app = create_app()
        with TestClient(app) as client:
            # ------------------------------------------------------------------
            # 1. CAPA DE VELOCIDAD: Ingesta Efímera (Caso Crítico -> F-DEN-02)
            # ------------------------------------------------------------------
            resp = client.post(
                "/api/v1/cases/ingest",
                json={
                    "raw_testimony": SYNTHETIC_CRITICAL_TESTIMONY,
                    "municipality": "Coyoacán",
                },
            )
            assert resp.status_code == 201, resp.text
            assert "no-store" in resp.headers.get("Cache-Control", "")

            data = resp.json()
            expected_sha256 = hashlib.sha256(
                SYNTHETIC_CRITICAL_TESTIMONY.encode("utf-8")
            ).hexdigest()

            assert data["sha256_hash"] == expected_sha256
            assert data["risk_level"] == "critico"
            assert data["emergency_alert"] is True
            assert data["applicable_format"] == "F-DEN-02"
            assert len(data["otp_token"]) >= 32

            # Verificar que el código QR es un PNG válido en Base64
            qr_bytes = base64.b64decode(data["qr_code_base64"])
            assert qr_bytes.startswith(b"\x89PNG\r\n\x1a\n")

            # Verificar que la respuesta efímera NO devuelve el testimonio ni hechos sensibles
            assert "raw_testimony" not in data
            assert "Mariana López" not in resp.text

            # ------------------------------------------------------------------
            # 2. INMUTABILIDAD WORM Y AISLAMIENTO MCP
            # ------------------------------------------------------------------
            vault_file = isolated_env["vault_dir"] / f"{expected_sha256}.evidence"
            nom151_file = isolated_env["vault_dir"] / f"{expected_sha256}.nom151.json"
            assert vault_file.is_file()
            assert nom151_file.is_file()
            assert vault_file.read_text(encoding="utf-8") == SYNTHETIC_CRITICAL_TESTIMONY

            # Permisos POSIX 0444 (solo lectura)
            file_mode = stat.S_IMODE(vault_file.stat().st_mode)
            assert file_mode == 0o444

            # Intentar sobrescribir archivo sellado debe fallar por sistema operativo y por MCP
            with pytest.raises(PermissionError):
                vault_file.write_text("intento de alteración forense", encoding="utf-8")

            with pytest.raises(FileExistsError, match="Violación de inmutabilidad WORM"):
                call_mcp_tool(
                    caller_node="ingesta_sellado",
                    server_name="mcp_custodia",
                    tool_name="store_immutable_evidence",
                    arguments={
                        "text": SYNTHETIC_CRITICAL_TESTIMONY,
                        "hash_sha256": expected_sha256,
                    },
                )

            dup_resp = client.post(
                "/api/v1/cases/ingest",
                json={
                    "raw_testimony": SYNTHETIC_CRITICAL_TESTIMONY,
                    "municipality": "Coyoacán",
                },
            )
            assert dup_resp.status_code == 409

            # Verificar que mcp_directorio y mcp_marco_juridico NUNCA recibieron raw_testimony
            mcp_traces = get_mcp_telemetry_trace()
            directorio_calls = [t for t in mcp_traces if t["server"] == "mcp_directorio"]
            juridico_calls = [t for t in mcp_traces if t["server"] == "mcp_marco_juridico"]
            assert directorio_calls, "Se esperaba invocación a mcp_directorio"
            assert juridico_calls, "Se esperaba invocación a mcp_marco_juridico"
            for call in directorio_calls:
                assert call["arg_keys"] == ["municipality", "risk_level"]
            for call in juridico_calls:
                assert call["arg_keys"] == ["violence_types"]

            # ------------------------------------------------------------------
            # 3. CAPA DE SERVICIO: Portal Institucional (OTP de un solo uso + AuditLog)
            # ------------------------------------------------------------------
            otp_token = data["otp_token"]
            portal_headers = {
                "X-Authority-User": "MP-AGENTE-7741",
                "X-Authority-Institution": "FGJCDMX-COYOACAN",
            }
            pdf_resp = client.get(
                f"/api/v1/portal/expediente/{otp_token}",
                headers=portal_headers,
            )
            assert pdf_resp.status_code == 200
            assert pdf_resp.headers["content-type"] == "application/pdf"
            assert pdf_resp.headers["X-Case-SHA256"] == expected_sha256

            # Inspeccionar texto del PDF entregado: debe incluir Relatoría + Anexo Crudo + SHA-256 + NOM-151
            reader = PdfReader(io.BytesIO(pdf_resp.content))
            assert len(reader.pages) >= 2
            full_pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
            assert "F-DEN-02" in full_pdf_text
            assert "ANEXO OBLIGATORIO" in full_pdf_text
            assert expected_sha256 in full_pdf_text
            assert "NOM-151-SCFI-2016" in full_pdf_text
            assert "intentó estrangularme" in full_pdf_text

            # Segundo intento con el MISMO OTP debe ser rechazado con 410 Gone (un solo uso estricto)
            replay_resp = client.get(
                f"/api/v1/portal/expediente/{otp_token}",
                headers=portal_headers,
            )
            assert replay_resp.status_code == 410

            # Verificar segundo caso (Riesgo Bajo -> Formato F-CON-01)
            resp_low = client.post(
                "/api/v1/cases/ingest",
                json={
                    "raw_testimony": SYNTHETIC_LOW_RISK_TESTIMONY,
                    "municipality": "Ecatepec Calle Falsa 123 CP 55000",
                },
            )
            assert resp_low.status_code == 201
            low_data = resp_low.json()
            assert low_data["risk_level"] == "bajo"
            assert low_data["emergency_alert"] is False
            assert low_data["applicable_format"] == "F-CON-01"

            # Canjear el segundo expediente para cerrarlo antes del pipeline Batch
            low_pdf_resp = client.get(
                f"/api/v1/portal/expediente/{low_data['otp_token']}",
                headers={
                    "X-Authority-User": "ORIENTADORA-09",
                    "X-Authority-Institution": "INSTANCIA-MUNICIPAL-ECATEPEC",
                },
            )
            assert low_pdf_resp.status_code == 200

            # Verificar registros obligatorios en audit_logs y que OTP nunca se guardó en claro
            session_factory = get_session_factory()
            with session_factory() as db:
                audits = list(db.scalars(select(AuditLog).order_by(AuditLog.id)).all())
                actions = [a.action for a in audits]
                assert "EXPEDIENTE_DELIVERED_SINGLE_USE" in actions
                assert "EXPEDIENTE_DENIED_ALREADY_CONSUMED" in actions
                assert any(a.authority_user == "MP-AGENTE-7741" for a in audits)

                stored_tokens = list(db.scalars(select(OneTimeToken)).all())
                for tok in stored_tokens:
                    assert tok.token_sha256 != otp_token
                    assert tok.is_consumed is True

            # ------------------------------------------------------------------
            # 4. CAPA DE LOTE (Batch) Y DASHBOARD ANALÍTICO CEIICH
            # ------------------------------------------------------------------
            batch_result = anonymize_closed_cases(purge_transient_pdf=True)
            assert batch_result["anonymized_cases"] == 2
            assert batch_result["purged_transient_pdfs"] == 2

            # Ejecutar el cron una segunda vez verifica idempotencia (0 duplicados)
            second_batch = anonymize_closed_cases(purge_transient_pdf=True)
            assert second_batch["anonymized_cases"] == 0

            analytics_resp = client.get("/api/v1/analytics/summary")
            assert analytics_resp.status_code == 200
            summary = analytics_resp.json()
            assert summary["total_anonymized_cases"] == 2
            assert summary["emergency_alerts_count"] == 1
            assert summary["emergency_rate_pct"] == 50.0
            assert summary["by_risk_level"] == {"critico": 1, "bajo": 1}
            assert summary["by_applicable_format"] == {"F-DEN-02": 1, "F-CON-01": 1}
            # La dirección "Calle Falsa 123 CP 55000" debió ser limpiada dejando solo "Ecatepec"
            assert summary["by_municipality"] == {"Coyoacán": 1, "Ecatepec": 1}

            # Verificar en BD que CeiichAnalytics no contiene nombres, direcciones ni testimonios
            with session_factory() as db:
                analytics_rows = list(db.scalars(select(CeiichAnalytics)).all())
                assert len(analytics_rows) == 2
                for row in analytics_rows:
                    assert "Calle" not in row.municipality
                    assert "55000" not in row.municipality
                closed_meta = list(db.scalars(select(CaseMetadata)).all())
                assert all(c.status == "ANONYMIZED" and c.sealed_pdf_path is None for c in closed_meta)

            # La bóveda forense WORM debe seguir intacta tras el purgado de PDFs transitorios
            assert vault_file.is_file()
            assert vault_file.read_text(encoding="utf-8") == SYNTHETIC_CRITICAL_TESTIMONY

        # ------------------------------------------------------------------
        # 5. AUDITORÍA ESTRICTA CERO-PII EN LOGS
        # ------------------------------------------------------------------
        # Emitir deliberadamente un log accidental con datos sensibles para probar el filtro
        logging.getLogger("ceiich").info(
            "Prueba defensiva URL=/portal/expediente/%s curp=LOHM940512MDFRPN09 tel=55-1234-5678",
            otp_token,
        )
        captured_logs = log_stream.getvalue()
        assert "Mariana López" not in captured_logs
        assert "LOHM940512MDFRPN09" not in captured_logs
        assert "55-1234-5678" not in captured_logs
        assert otp_token not in captured_logs
        assert "intentó estrangularme" not in captured_logs
    finally:
        root_logger.removeHandler(stream_handler)


def test_context_window_isolation_and_hallucination_retries(
    isolated_env: dict[str, Path],
) -> None:
    """
    Verifica:
    1. Rechazo estricto de historial conversacional (`messages`) y argumentos ilegales a MCP.
    2. Reintento automático cuando `verificacion_alucinaciones` detecta hechos inventados
       y corte determinista al alcanzar el máximo de 2 reintentos.
    """
    # 1. Prohibición de pasar `messages` entre nodos
    with pytest.raises(ContextPolicyViolationError, match="historial conversacional"):
        ContextWindowManager.slice_state_for_node(
            "triaje_riesgo",
            {"case_id": "X1", "raw_testimony": "texto", "messages": ["hola"]},
        )

    # Prohibición de enviar raw_testimony al servidor MCP de directorio
    with pytest.raises(ContextPolicyViolationError, match="argumentos no autorizados"):
        ContextWindowManager.build_mcp_payload(
            caller_node="extraccion_hechos",
            server_name="mcp_directorio",
            tool_name="get_care_route",
            candidate_args={
                "municipality": "Coyoacán",
                "risk_level": "medio",
                "raw_testimony": "fuga prohibida",
            },
        )

    # 2. Caso A: Alucinación en intento 0 -> corrección exitosa en reintento 1
    def hallucinate_once(bounded_text: str, retry_count: int) -> FactsExtraction | None:
        if retry_count == 0:
            return FactsExtraction(
                modo="Agresión ocurrida el 29 de diciembre de 2099",
                tiempo="el 29 de diciembre de 2099 a las 04:45",
                lugar="en nave espacial inexistente",
                violence_types=["fisica"],
                verbatim_anchors=["cita completamente inventada que no existe"],
            )
        return None  # En retry_count == 1 usa el extractor fiel determinista

    set_test_extraction_interceptor(hallucinate_once)
    state_recovered = case_workflow.invoke(
        {
            "case_id": "CEIICH-RETRY-OK",
            "raw_testimony": (
                "El día 10 de octubre de 2026 en mi domicilio mi pareja me empujó "
                "y me quitó mis documentos de identidad."
            ),
            "municipality": "Coyoacán",
        }
    )
    assert state_recovered["hallucination_verified"] is True
    assert state_recovered["retry_count"] == 1
    assert state_recovered["execution_path"].count("extraccion_hechos") == 2  # 1 inicial + 1 reintento

    # 3. Caso B: Alucinación persistente -> se detiene exactamente tras máximo 2 reintentos (1 inicial + 2 reintentos = 3)
    def always_hallucinate(_bounded_text: str, _retry_count: int) -> FactsExtraction:
        return FactsExtraction(
            modo="Hecho no respaldado 9999",
            tiempo="año 2099",
            lugar="lugar inventado",
            violence_types=["psicologica"],
            verbatim_anchors=["frase inexistente en testimonio"],
        )

    set_test_extraction_interceptor(always_hallucinate)
    state_capped = case_workflow.invoke(
        {
            "case_id": "CEIICH-RETRY-MAX",
            "raw_testimony": (
                "Desde hace tres semanas recibo insultos constantes en la oficina de trabajo "
                "frente a mis compañeras de área."
            ),
            "municipality": "Coyoacán",
        }
    )
    assert state_capped["hallucination_verified"] is False
    # Exactamente 1 ejecución inicial + 2 reintentos máximos = 3 pasadas por extraccion_hechos
    assert state_capped["execution_path"].count("extraccion_hechos") == 3


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
