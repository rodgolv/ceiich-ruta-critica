# CEIICH (UNAM) — Backend MVP de Ruta Crítica y Asistencial

Backend on-premise diseñado para el **Centro de Investigaciones Interdisciplinarias en Ciencias y Humanidades (CEIICH - UNAM)**. Implementa una arquitectura orientada a **prevenir la revictimización institucional** y **preservar la cadena de custodia digital** en la atención a mujeres en situación de violencia conforme a la **LGAMVLV**.

---

## 1. Arquitectura General

El sistema articula cuatro pilares de ingeniería de software y seguridad de datos:

1. **Orquestación Determinista (`app/graph/` con LangGraph):**
   - `ingesta_sellado`: Invoca al servidor aislado `mcp_custodia` para calcular el hash `SHA-256` y almacenar el relato crudo en bóveda inmutable WORM (`0444`) con constancia stub `NOM-151-SCFI-2016` **antes** de cualquier llamada al modelo generativo.
   - `triaje_riesgo`: Clasifica el riesgo (`bajo`, `medio`, `critico`) y dispara una `conditional_edge` hacia `protocolo_emergencia` si detecta riesgo feminicida o emergencia médica/policial inmediata.
   - `extraccion_hechos`: Extrae `modo`, `tiempo`, `lugar` y tipos de violencia según la **LGAMVLV**, enriqueciendo el caso vía `mcp_marco_juridico` (`F-CON-01` o `F-DEN-02`) y `mcp_directorio`.
   - `verificacion_alucinaciones`: Audita que las citas, cifras y circunstancias extraídas consten literalmente en el testimonio crudo; ante cualquier inconsistencia regresa a `extraccion_hechos` (máximo **2 reintentos**).
   - `empaquetado_qr`: Construye el expediente PDF sellado (Relatoría + Marco LGAMVLV + Ruta Asistencial + **Anexo Obligatorio con el texto crudo íntegro, Hash SHA-256 y recibo NOM-151**) y genera un token OTP criptográfico de un solo uso con código QR dinámico.

2. **Servidores MCP Aislados (`mcp_servers/`):**
   - Ejecutados como subprocesos independientes vía `stdio` mediante el SDK oficial `mcp` (`FastMCP`), impidiendo que el grafo toque disco o catálogos de forma directa:
     - `mcp_custodia`: `hash_evidence(text)` y `store_immutable_evidence(text, hash_sha256)`.
     - `mcp_marco_juridico`: `get_legal_context(violence_types)` con artículos de la LGAMVLV y códigos `F-CON-01` / `F-DEN-02`.
     - `mcp_directorio`: `get_care_route(municipality, risk_level)` con Centros de Salud (NOM-046), Psicología, CJM y Fiscalías.

3. **Gestor Estricto de Ventana de Contexto (`app/core/context_manager.py`):**
   - Presupuesto determinista de tokens por nodo.
   - **Proyección estricta de llaves (`State Slicing`):** Prohíbe historiales conversacionales (`messages`) y garantiza mínimo privilegio (por ejemplo, `mcp_directorio` recibe exclusivamente `municipality` y `risk_level`, jamás `raw_testimony`).

4. **Arquitectura Lambda y Privacidad Cero-PII:**
   - **Capa de Velocidad (`POST /api/v1/cases/ingest`):** Captura efímera con cabeceras `Cache-Control: no-store`, devolviendo únicamente el token OTP, QR en Base64 y sello SHA-256.
   - **Capa de Servicio (`GET /api/v1/portal/expediente/{otp_token}` y `GET /api/v1/analytics/summary`):** Valida el OTP por única vez (guardado solo como hash `SHA-256`), registra obligatoriamente cada acceso o rechazo en `audit_logs` (autoridad, institución, IP, timestamp y acción) y entrega el PDF.
   - **Capa de Lote (`batch/anonymize_pipeline.py`):** Proceso `cron` idempotente que depura casos cerrados/expirados, limpia cualquier residuo de dirección o PDF transitorio y alimenta `ceiich_analytics` para investigación académica del CEIICH.
   - **Filtro `ZeroPIILogFilter` (`app/core/logging_security.py`):** Bloquea testimonios, CURP, RFC, correos, teléfonos y tokens OTP en todos los loggers (`uvicorn`, `fastapi`, `sqlalchemy`, `langgraph`).

---

## 2. Despliegue On-Premise con Docker Compose

```bash
cp .env.example .env
# Levantar PostgreSQL 16 + Backend FastAPI
docker compose up -d --build

# Ejecutar el pipeline Batch de anonimización (ej. desde crontab del servidor UNAM)
docker compose --profile batch run --rm batch_anonymizer
```

Para integrar **Google Vertex AI** en producción, establecer en `.env`:
```env
MOCK_LLM=false
GCP_PROJECT_ID=tu-proyecto-gcp-unam
GCP_LOCATION=us-central1
VERTEX_MODEL_NAME=gemini-1.5-pro
VERTEX_TEMPERATURE=0.1
```

---

## 3. Ejecución Local y Suite de Pruebas End-to-End

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

# Ejecutar verificación integral E2E con casos sintéticos ficticios
pytest tests/test_flow.py -v

# Iniciar servidor local en modo MOCK_LLM=true
uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log
```

---

## 4. Ejemplo Rápido de Uso de la API

### 1) Captura efímera (Speed Layer)
```bash
curl -s -X POST http://localhost:8000/api/v1/cases/ingest \
  -H "Content-Type: application/json" \
  -d '{
    "raw_testimony": "El día 18 de noviembre de 2026 en mi domicilio mi expareja me quitó mis documentos y me amenazó de muerte.",
    "municipality": "Coyoacán"
  }'
```

### 2) Retiro institucional único con bitácora forense (Serving Layer)
```bash
curl -i http://localhost:8000/api/v1/portal/expediente/<OTP_TOKEN> \
  -H "X-Authority-User: MP-FISCAL-042" \
  -H "X-Authority-Institution: FGJCDMX-COYOACAN" \
  --output expediente_sellado.pdf
```

### 3) Anonimización por lotes y consulta agregada CEIICH
```bash
python -m batch.anonymize_pipeline
curl -s http://localhost:8000/api/v1/analytics/summary | python -m json.tool
```
