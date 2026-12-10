# Especificación Arquitectónica y Diagramas UML — Sistema de Ruta Crítica y Asistencial (CEIICH - UNAM)

Este documento reúne el modelado completo de arquitectura e ingeniería de software del backend MVP [`ceiich-ruta-critica`](../README.md), diseñado para preservar la **cadena de custodia digital** y prevenir la **revictimización institucional** bajo principios de **Cero-PII en logs y metadatos**.

---

## 1. Diagrama de Contexto del Sistema

Delimita la frontera del sistema on-premise alojado en infraestructura universitaria frente a los actores humanos, procesos programados y servicios externos opcionales o futuros.

```mermaid
flowchart LR
    subgraph Actores["Actores e Interacciones Externas"]
        USUARIA["«Actor» Usuaria o Acompañante (Captura efímera sin caché)"]
        AUTORIDAD["«Actor» Autoridad Receptora (MP Fiscalía, CJM, Salud NOM-046)"]
        CEIICH["«Actor» Investigadora/or CEIICH - UNAM"]
        CRON["«Actor Técnico» Planificador Cron On-Premise"]
    end

    subgraph FronteraUNAM["Servidor On-Premise UNAM (Docker Compose)"]
        SISTEMA["«Sistema» Backend Ruta Crítica y Custodia Digital CEIICH-UNAM"]
    end

    subgraph Externos["Servicios Externos / Integraciones"]
        VERTEX["«Sistema Externo» Google Vertex AI (Gemini 1.5 Pro temp=0.1 / Opcional con MOCK_LLM)"]
        PSC["«Sistema Externo Futuro» PSC Acreditado NOM-151-SCFI-2016 ( Sellado RFC 3161 )"]
    end

    USUARIA -- "1. Envía relato libre y municipio (HTTPS POST)" --> SISTEMA
    SISTEMA -- "2. Devuelve solo Token OTP, QR dinámico y SHA-256 (no-store)" --> USUARIA
    USUARIA -. "3. Presenta QR / OTP único" .-> AUTORIDAD
    AUTORIDAD -- "4. Canjea OTP + Cabeceras de Autoridad (HTTPS GET)" --> SISTEMA
    SISTEMA -- "5. Entrega PDF sellado (Relatoría + Anexo Crudo + SHA-256)" --> AUTORIDAD
    CRON -- "6. Dispara pipeline de anonimización por lotes" --> SISTEMA
    CEIICH -- "7. Consulta indicadores desidentificados (HTTPS GET)" --> SISTEMA
    SISTEMA -- "8. Estadísticas agregadas sin PII" --> CEIICH
    SISTEMA -. "Prompts acotados por presupuesto de tokens" .-> VERTEX
    SISTEMA -. "Hash SHA-256 (sin texto crudo) vía stub TSP" .-> PSC
```

---

## 2. Diagrama Lógico del Sistema

Representa la descomposición lógica en subsistemas: **Arquitectura Lambda** (Velocidad, Servicio y Lote), **Orquestación Determinista con LangGraph**, **Control de Ventana de Contexto**, **Aislamiento de Herramientas vía MCP (`stdio`)** y **Almacenamiento Diferenciado**.

```mermaid
flowchart TD
    subgraph Transversal["Seguridad Transversal y Privacidad"]
        LOGF["ZeroPIILogFilter (Redacción CURP, RFC, Tel, Email, OTP)"]
        NOCACHE["Política HTTP Anti-Caché (Cache-Control: no-store)"]
        ERR422["Sanitized Validation Handler (Sin eco de input en errores 422)"]
    end

    subgraph LambdaAPI["Capa de Presentación y API (FastAPI - Arquitectura Lambda)"]
        SPEED["Capa de Velocidad: app/api/speed.py (POST /api/v1/cases/ingest)"]
        SERVING_P["Capa de Servicio - Portal: app/api/serving.py (GET /portal/expediente/{otp})"]
        SERVING_A["Capa de Servicio - Analítica: app/api/serving.py (GET /analytics/summary)"]
        BATCH["Capa de Lote (Cron): batch/anonymize_pipeline.py"]
    end

    subgraph CoreAI["Núcleo de Orquestación Determinista e IA"]
        GRAPH["LangGraph StateGraph (app/graph/workflow.py y nodes.py)"]
        CTXM["ContextWindowManager (State Slicing + Token Budget por nodo)"]
        LLMP["LLMProvider (ChatVertexAI temp=0.1 o Motor Determinista MOCK_LLM)"]
        PDFG["PDFGenerator + Security QR/OTP (ReportLab + qrcode)"]
    end

    subgraph MCPLayer["Frontera de Aislamiento MCP (Subprocesos stdio independientes)"]
        BRIDGE["MCP Stdio Client Bridge (app/graph/mcp_bridge.py)"]
        MCP1["mcp_custodia (SHA-256 + Escritura WORM + Stub NOM-151)"]
        MCP2["mcp_marco_juridico (Catálogo LGAMVLV + F-CON-01 / F-DEN-02)"]
        MCP3["mcp_directorio (Ruta Salud, Psicología, CJM y Fiscalías)"]
    end

    subgraph DataLayer["Capa de Persistencia On-Premise"]
        DB[("PostgreSQL 16 / SQLite (Metadatos, Hash OTP, AuditLog, Analytics)")]
        WORM[("Bóveda WORM Inmutable (Archivos .evidence y .nom151.json modo 0444)")]
        PDFSTORE[("Almacén PDF Transitorio (Archivos .pdf modo 0600)")]
    end

    SPEED --> GRAPH
    GRAPH --> CTXM
    GRAPH --> LLMP
    GRAPH --> PDFG
    GRAPH --> BRIDGE
    BRIDGE --> MCP1
    BRIDGE --> MCP2
    BRIDGE --> MCP3

    MCP1 --> WORM
    PDFG --> PDFSTORE
    SPEED --> DB
    SERVING_P --> DB
    SERVING_P --> PDFSTORE
    BATCH --> DB
    BATCH --> PDFSTORE
    SERVING_A --> DB
```

---

## 3. Diagrama de Casos de Uso

Modela los casos de uso funcionales por actor e identifica las dependencias obligatorias (`«include»`) y extensiones condicionales (`«extend»`).

```mermaid
flowchart LR
    USUARIA["«Actor» Usuaria"]
    AUTORIDAD["«Actor» Autoridad Receptora"]
    CRON["«Actor» Cron Batch"]
    INV["«Actor» Investigador/a CEIICH"]

    subgraph Sistema["Frontera del Sistema: Ruta Crítica y Asistencial (CEIICH - UNAM)"]
        CU01(["CU-01: Registrar testimonio efímero y obtener QR/OTP"])
        CU02(["CU-02: Generar hash SHA-256 y sellar evidencia WORM + NOM-151"])
        CU03(["CU-03: Evaluar nivel de riesgo (Triaje)"])
        CU04(["CU-04: Activar alerta de emergencia médica/policial inmediata"])
        CU05(["CU-05: Extraer hechos LGAMVLV y asignar formato F-CON-01 / F-DEN-02"])
        CU06(["CU-06: Verificar respaldo literal anti-alucinaciones"])
        CU07(["CU-07: Empaquetar PDF con Anexo Crudo y emitir OTP único"])

        CU08(["CU-08: Retirar expediente PDF mediante token OTP"])
        CU09(["CU-09: Registrar auditoría forense (AuditLog) e invalidar OTP"])

        CU10(["CU-10: Anonimizar casos cerrados y purgar PDFs transitorios"])
        CU11(["CU-11: Consultar resumen estadístico desidentificado"])
    end

    USUARIA --> CU01
    CU01 -. "«include»" .-> CU02
    CU01 -. "«include»" .-> CU03
    CU04 -. "«extend» [riesgo == critico]" .-> CU03
    CU01 -. "«include»" .-> CU05
    CU05 -. "«include»" .-> CU06
    CU01 -. "«include»" .-> CU07

    AUTORIDAD --> CU08
    CU08 -. "«include»" .-> CU09

    CRON --> CU10
    INV --> CU11
```

---

## 4. Diagrama Entidad-Relación (ERD)

Modela el esquema relacional implementado en [`app/db/models.py`](../app/db/models.py), destacando llaves primarias (`PK`), foráneas (`FK`), únicas (`UK`), tipos de datos, relaciones y cardinalidades.

```mermaid
erDiagram
    CASE_METADATA ||--o| ONE_TIME_TOKENS : "1 : 0..1 protege_retiro_unico"
    CASE_METADATA |o--o{ AUDIT_LOGS : "0..1 : 0..N traza_accesos_portal"
    CASE_METADATA |o--o| CEIICH_ANALYTICS : "0..1 : 0..1 deriva_hash_irreversible"

    CASE_METADATA {
        varchar_64 case_id PK "NOT NULL - Folio unico CEIICH-XXXXXXXXXXXX"
        varchar_64 sha256_hash UK "NOT NULL, UNIQUE, INDEX - Digest UTF-8 del relato crudo"
        text nom151_stamp "NOT NULL - JSON constancia stub NOM-151-SCFI-2016"
        varchar_512 immutable_vault_ref "NOT NULL - URI hacia archivo .evidence (0444)"
        varchar_512 sealed_pdf_path "NULLABLE - URI PDF (0600), se vuelve NULL tras Batch"
        varchar_120 municipality "NOT NULL, INDEX - Municipio o alcaldia sin calle ni numero"
        varchar_32 risk_level "NOT NULL, INDEX - Dominio: bajo, medio, critico"
        boolean emergency_alert "NOT NULL, DEFAULT false - Bandera de riesgo feminicida"
        text violence_types_json "NOT NULL, DEFAULT [] - JSON array de claves LGAMVLV"
        varchar_32 applicable_format "NOT NULL - Dominio: F-CON-01 o F-DEN-02"
        varchar_32 status "NOT NULL, INDEX - Dominio: SEALED, CLOSED, ANONYMIZED"
        timestamptz created_at "NOT NULL - Fecha/hora UTC de sellado"
        timestamptz closed_at "NULLABLE - Fecha/hora UTC de consumo o expiracion"
    }

    ONE_TIME_TOKENS {
        integer id PK "AUTOINCREMENT, NOT NULL"
        varchar_64 case_id FK "NOT NULL, UNIQUE - FK -> case_metadata.case_id ON DELETE CASCADE"
        varchar_64 token_sha256 UK "NOT NULL, UNIQUE, INDEX - Solo hash SHA-256 del OTP"
        timestamptz expires_at "NOT NULL - Ventana maxima de validez UTC"
        boolean is_consumed "NOT NULL, DEFAULT false - Garantiza un solo uso"
        timestamptz consumed_at "NULLABLE - Timestamp UTC del primer y unico canje"
    }

    AUDIT_LOGS {
        integer id PK "AUTOINCREMENT, NOT NULL"
        timestamptz timestamp "NOT NULL, INDEX - Instante UTC exacto del evento"
        varchar_128 authority_user "NOT NULL - Identificador X-Authority-User"
        varchar_128 authority_institution "NOT NULL - Dependencia X-Authority-Institution"
        varchar_64 client_ip "NOT NULL - IP origen o X-Forwarded-For"
        varchar_64 action "NOT NULL, INDEX - Resultado (DELIVERED, DENIED_CONSUMED, etc.)"
        varchar_64 case_id "NULLABLE, INDEX - Folio asociado (NULL si token no existe)"
        varchar_16 token_hash_prefix "NOT NULL - Primeros 12 hex del hash OTP para correlacion"
    }

    CEIICH_ANALYTICS {
        integer id PK "AUTOINCREMENT, NOT NULL"
        varchar_64 source_case_hash UK "NOT NULL, UNIQUE - SHA-256 salado irreversible para idempotencia"
        varchar_7 period_bucket "NOT NULL, INDEX - Generalizacion temporal YYYY-MM"
        varchar_120 municipality "NOT NULL, INDEX - Demarcacion sanitizada sin digitos ni calles"
        varchar_32 risk_level "NOT NULL, INDEX - bajo, medio, critico"
        text violence_types_json "NOT NULL - Categorias normativas LGAMVLV"
        varchar_32 applicable_format "NOT NULL, INDEX - F-CON-01 o F-DEN-02"
        boolean emergency_triggered "NOT NULL, DEFAULT false"
        timestamptz anonymized_at "NOT NULL - Timestamp UTC de ejecucion Batch"
    }
```

### Matriz de Cardinalidades y Restricciones de Integridad

| Relación | Cardinalidad | Restricciones de Integridad y Privacidad |
| :--- | :---: | :--- |
| `CASE_METADATA` — `ONE_TIME_TOKENS` | `1 : 0..1` | `UNIQUE(case_id)` + `FOREIGN KEY ON DELETE CASCADE`. `UNIQUE(token_sha256)`: **prohibido almacenar el OTP en texto plano**; comparación en tiempo constante (`hmac.compare_digest`). |
| `CASE_METADATA` — `AUDIT_LOGS` | `0..1 : 0..N` | Sin `FK` rígida (`case_id` nullable) para permitir auditar **intentos fallidos con tokens falsos o inexistentes** (`EXPEDIENTE_DENIED_INVALID_TOKEN`) y conservar la bitácora aunque se depuren tablas operativas. |
| `CASE_METADATA` — `CEIICH_ANALYTICS` | `0..1 : 0..1` (lógica irreversible) | Desacoplamiento criptográfico: `source_case_hash = SHA256("CEIICH-ANALYTICS-V1:" + case_id + ":" + sha256_hash)` con `UNIQUE` para garantizar idempotencia del `cron` impidiendo re-identificación inversa. |
| **Invariante Global Cero-PII** | N/A | Ninguna de las 4 tablas posee columnas para nombre, CURP, teléfono, domicilio exacto ni `raw_testimony`. La fecha en `CEIICH_ANALYTICS` se trunca a nivel mensual (`YYYY-MM`). |

---

## 5. Diagramas de Clases UML por Módulo

### 5.1 Módulo `app.core` (Configuración, Seguridad, Ventana de Contexto y Proveedor LLM)

```mermaid
classDiagram
    class Settings {
        +String app_env
        +String app_name
        +String log_level
        +bool mock_llm
        +String gcp_project_id
        +String gcp_location
        +String vertex_model_name
        +float vertex_temperature
        +String database_url
        +int otp_ttl_minutes
        +String portal_base_url
        +String nom151_tsa_authority
        +resolved_vault_dir() Path
        +resolved_pdf_dir() Path
    }

    class ZeroPIILogFilter {
        +filter(record) bool
    }

    class ContextPolicyViolationError {
        <<Exception>>
    }

    class ContextWindowManager {
        +Dict NODE_TOKEN_BUDGETS$
        +Dict NODE_ALLOWED_KEYS$
        +Dict MCP_ALLOWED_ARGS$
        +Set FORBIDDEN_HISTORY_KEYS$
        +estimate_tokens(text) int$
        +slice_state_for_node(node_name, state) Dict$
        +enforce_prompt_budget(node_name, text_segment) Tuple$
        +build_mcp_payload(caller_node, server_name, tool_name, candidate_args) Dict$
    }

    class SecurityUtils {
        <<module>>
        +hash_otp_token(raw_token) String$
        +generate_single_use_otp() Tuple$
        +constant_time_hash_equals(hash_a, hash_b) bool$
        +generate_qr_base64(target_url) String$
    }

    class TriageAssessment {
        <<Pydantic BaseModel>>
        +String risk_level
        +List~String~ indicators
        +String rationale
    }

    class FactsExtraction {
        <<Pydantic BaseModel>>
        +String modo
        +String tiempo
        +String lugar
        +List~String~ violence_types
        +List~String~ verbatim_anchors
    }

    class HallucinationAudit {
        <<Pydantic BaseModel>>
        +bool is_grounded
        +List~String~ inconsistencies
        +String verification_notes
    }

    class LLMProvider {
        <<module>>
        +assess_risk(bounded_testimony) TriageAssessment$
        +extract_facts(bounded_testimony, municipality, retry_count, feedback) FactsExtraction$
        +verify_hallucinations(raw_testimony, extracted) HallucinationAudit$
    }

    ContextWindowManager ..> ContextPolicyViolationError : lanza
    LLMProvider ..> Settings : lee configuracion
    LLMProvider ..> TriageAssessment : produce
    LLMProvider ..> FactsExtraction : produce
    LLMProvider ..> HallucinationAudit : produce
```

### 5.2 Módulo `app.db` (Persistencia SQLAlchemy 2.0)

```mermaid
classDiagram
    class Base {
        <<DeclarativeBase>>
    }

    class CaseMetadata {
        +String case_id
        +String sha256_hash
        +String nom151_stamp
        +String immutable_vault_ref
        +Optional~String~ sealed_pdf_path
        +String municipality
        +String risk_level
        +bool emergency_alert
        +String violence_types_json
        +String applicable_format
        +String status
        +datetime created_at
        +Optional~datetime~ closed_at
    }

    class OneTimeToken {
        +int id
        +String case_id
        +String token_sha256
        +datetime expires_at
        +bool is_consumed
        +Optional~datetime~ consumed_at
    }

    class AuditLog {
        +int id
        +datetime timestamp
        +String authority_user
        +String authority_institution
        +String client_ip
        +String action
        +Optional~String~ case_id
        +String token_hash_prefix
    }

    class CeiichAnalytics {
        +int id
        +String source_case_hash
        +String period_bucket
        +String municipality
        +String risk_level
        +String violence_types_json
        +String applicable_format
        +bool emergency_triggered
        +datetime anonymized_at
    }

    class SessionManager {
        <<module>>
        +get_engine() Engine$
        +get_session_factory() sessionmaker$
        +init_db() void$
        +get_db() Generator~Session~$
    }

    Base <|-- CaseMetadata
    Base <|-- OneTimeToken
    Base <|-- AuditLog
    Base <|-- CeiichAnalytics
    CaseMetadata "1" *-- "0..1" OneTimeToken : otp_record
    SessionManager ..> Base : inicializa esquema
```

### 5.3 Módulos `app.graph` y `mcp_servers` (Orquestación LangGraph y Servidores MCP)

```mermaid
classDiagram
    class CaseState {
        <<TypedDict>>
        +String case_id
        +String raw_testimony
        +String municipality
        +String sha256_hash
        +Dict nom151_stamp
        +String immutable_vault_ref
        +String risk_level
        +String triage_rationale
        +bool emergency_alert
        +Dict emergency_protocol
        +Dict extracted_facts
        +List~String~ violence_types
        +Dict legal_context
        +String applicable_format
        +Dict care_route
        +bool hallucination_verified
        +Optional~String~ hallucination_feedback
        +String hallucination_notes
        +int retry_count
        +String sealed_pdf_path
        +String otp_token
        +String otp_token_sha256
        +String qr_code_base64
        +List~String~ execution_path
    }

    class GraphNodes {
        <<module>>
        +ingesta_sellado(state) Dict$
        +triaje_riesgo(state) Dict$
        +protocolo_emergencia(state) Dict$
        +extraccion_hechos(state) Dict$
        +verificacion_alucinaciones(state) Dict$
        +empaquetado_qr(state) Dict$
    }

    class WorkflowBuilder {
        <<module>>
        +int MAX_HALLUCINATION_RETRIES$
        +route_after_triage(state) String$
        +route_after_verification(state) String$
        +build_case_workflow() CompiledStateGraph$
    }

    class MCPBridge {
        <<module>>
        +call_mcp_tool(caller_node, server_name, tool_name, arguments) Dict$
        +get_mcp_telemetry_trace() List~Dict~$
    }

    class MCPCustodiaServer {
        <<FastMCP stdio>>
        +hash_evidence(text) Dict
        +store_immutable_evidence(text, hash_sha256) Dict
    }

    class MCPMarcoJuridicoServer {
        <<FastMCP stdio>>
        +get_legal_context(violence_types) Dict
    }

    class MCPDirectorioServer {
        <<FastMCP stdio>>
        +get_care_route(municipality, risk_level) Dict
    }

    WorkflowBuilder ..> CaseState : tipa grafo
    WorkflowBuilder ..> GraphNodes : ensambla nodos
    GraphNodes ..> MCPBridge : invoca herramientas
    MCPBridge ..> MCPCustodiaServer : subproceso stdio
    MCPBridge ..> MCPMarcoJuridicoServer : subproceso stdio
    MCPBridge ..> MCPDirectorioServer : subproceso stdio
```

### 5.4 Módulos `app.api`, `app.services` y `batch` (Arquitectura Lambda y Documentos)

```mermaid
classDiagram
    class CaseIngestRequest {
        <<Pydantic v2>>
        +String raw_testimony
        +String municipality
    }

    class CaseIngestResponse {
        <<Pydantic v2>>
        +String case_id
        +String otp_token
        +String qr_code_base64
        +String portal_redeem_url
        +datetime expires_at
        +String sha256_hash
        +String risk_level
        +bool emergency_alert
        +String applicable_format
    }

    class AnalyticsSummaryResponse {
        <<Pydantic v2>>
        +int total_anonymized_cases
        +int emergency_alerts_count
        +float emergency_rate_pct
        +Dict by_risk_level
        +Dict by_violence_type
        +Dict by_municipality
        +Dict by_applicable_format
        +Dict by_period_bucket
    }

    class SpeedRouter {
        <<FastAPI APIRouter>>
        +ingest_case(payload, response, db) CaseIngestResponse
    }

    class ServingRouter {
        <<FastAPI APIRouter>>
        +redeem_case_expediente(otp_token, request, user, institution, db) Response
        +get_ceiich_analytics_summary(db) AnalyticsSummaryResponse
    }

    class PDFGeneratorService {
        <<ReportLab>>
        +generate_case_pdf(output_dir, case_id, raw_testimony, sha256_hash, ...) Path
    }

    class BatchAnonymizer {
        <<Cron Script>>
        +sanitize_municipality_label(raw_municipality) String
        +anonymize_closed_cases(purge_transient_pdf) Dict
    }

    SpeedRouter ..> CaseIngestRequest : valida
    SpeedRouter ..> CaseIngestResponse : retorna no-store
    ServingRouter ..> AnalyticsSummaryResponse : retorna
    SpeedRouter ..> PDFGeneratorService : mediante empaquetado_qr
    BatchAnonymizer ..> ServingRouter : alimenta tabla CeiichAnalytics
```

---

## 6. Diagrama de Flujo del Pipeline Determinista

Detalla la secuencia algorítmica paso a paso desde la recepción del testimonio hasta la emisión del QR/OTP, mostrando las validaciones de inmutabilidad WORM y las dos bifurcaciones condicionales del `StateGraph`.

```mermaid
flowchart TD
    START(["Inicio: POST /api/v1/cases/ingest"]) --> VAL{"¿Payload Pydantic v2 válido?"}
    VAL -- "No" --> E422["Responder HTTP 422 sanitizado (sin reflejar input)"]
    VAL -- "Sí" --> N1["Nodo 1: ingesta_sellado (State Slice: case_id, raw_testimony, municipality)"]

    N1 --> MCP_H["MCP Custodia: hash_evidence(text) -> SHA-256"]
    MCP_H --> WORM_CHK{"¿Existe {sha256}.evidence en bóveda?"}
    WORM_CHK -- "Sí (Violación WORM)" --> E409["Abortar con FileExistsError -> HTTP 409 Conflict"]
    WORM_CHK -- "No" --> MCP_S["MCP Custodia: Escribir con O_CREAT + O_EXCL, chmod 0444 y generar stub NOM-151"]

    MCP_S --> N2["Nodo 2: triaje_riesgo (Aplicar Token Budget 1800 tokens)"]
    N2 --> COND_R{"¿risk_level == critico?"}

    COND_R -- "Sí (Riesgo Feminicida)" --> N2E["Nodo 2b: protocolo_emergencia (Sin raw_testimony)"]
    N2E --> MCP_DE["MCP Directorio: get_care_route(municipality, critico) + Activar Alerta 911"]
    MCP_DE --> N3

    COND_R -- "No (bajo o medio)" --> N3["Nodo 3: extraccion_hechos (Token Budget 2400 tokens)"]
    N3 --> MCP_L["MCP Marco Jurídico: get_legal_context(violence_types) -> F-CON-01 / F-DEN-02"]
    MCP_L --> MCP_D["MCP Directorio: get_care_route(municipality, risk_level)"]

    MCP_D --> N4["Nodo 4: verificacion_alucinaciones (Contrastar citas, cifras y términos vs crudo)"]
    N4 --> COND_V{"¿Hechos 100% respaldados?"}

    COND_V -- "No" --> RETRY_CHK{"¿retry_count + 1 <= 2?"}
    RETRY_CHK -- "Sí (Máx. 2 reintentos)" --> INC["Incrementar retry_count y adjuntar hallucination_feedback"]
    INC --> N3
    RETRY_CHK -- "No (Límite alcanzado)" --> WARN["Marcar advertencia: prevalece exclusivamente Anexo Crudo"]
    WARN --> N5

    COND_V -- "Sí" --> N5["Nodo 5: empaquetado_qr"]
    N5 --> GEN_PDF["Generar PDF ReportLab (Relatoría + LGAMVLV + Ruta + Anexo Crudo + SHA-256 + NOM-151)"]
    GEN_PDF --> GEN_OTP["Generar OTP 256-bit, calcular SHA-256 del token y renderizar QR PNG en memoria"]
    GEN_OTP --> DB_SAVE["Guardar CaseMetadata (sin PII) + OneTimeToken (solo hash SHA-256)"]
    DB_SAVE --> END_OK(["Fin: HTTP 201 Created con Cache-Control: no-store"])
```

---

## 7. Diagramas de Secuencia UML

### 7.1 Secuencia de Captura Efímera y Aislamiento MCP (Capa de Velocidad)

```mermaid
sequenceDiagram
    autonumber
    actor U as Usuaria
    participant API as FastAPI Speed Layer
    participant G as LangGraph StateGraph
    participant CM as ContextWindowManager
    participant MC as mcp_custodia (stdio)
    participant LLM as Vertex AI / MockLLM
    participant MJ as mcp_marco_juridico (stdio)
    participant MD as mcp_directorio (stdio)
    participant PDF as PDF & QR Service
    participant DB as PostgreSQL / SQLite

    U->>API: POST /api/v1/cases/ingest (raw_testimony, municipality)
    API->>G: invoke(case_id, raw_testimony, municipality)

    G->>CM: slice_state_for_node("ingesta_sellado")
    G->>MC: hash_evidence(text)
    MC-->>G: sha256_hash
    G->>MC: store_immutable_evidence(text, sha256_hash)
    Note over MC: Creación exclusiva O_EXCL + chmod 0444 + Stub NOM-151
    MC-->>G: vault_uri, nom151_stamp

    G->>CM: slice_state_for_node("triaje_riesgo") + enforce_prompt_budget()
    G->>LLM: assess_risk(bounded_text)
    LLM-->>G: TriageAssessment(risk_level, rationale)

    opt risk_level == "critico"
        G->>CM: slice_state_for_node("protocolo_emergencia") [SIN raw_testimony]
        G->>MD: get_care_route(municipality, "critico")
        MD-->>G: Contactos 911 + CJM + Urgencias
    end

    loop Máximo 1 intento inicial + 2 reintentos si hay alucinación
        G->>CM: slice_state_for_node("extraccion_hechos") + enforce_prompt_budget()
        G->>LLM: extract_facts(bounded_text, feedback)
        LLM-->>G: FactsExtraction(modo, tiempo, lugar, violence_types)
        G->>MJ: get_legal_context(violence_types) [SIN raw_testimony]
        MJ-->>G: LGAMVLV articles + F-CON-01 / F-DEN-02
        G->>MD: get_care_route(municipality, risk_level) [SIN raw_testimony]
        MD-->>G: Ruta Salud, Psicología, CJM, Fiscalía

        G->>CM: slice_state_for_node("verificacion_alucinaciones")
        G->>LLM: verify_hallucinations(raw_testimony, extracted_facts)
        LLM-->>G: HallucinationAudit(is_grounded, inconsistencies)
    end

    G->>PDF: generate_case_pdf() + generate_single_use_otp() + generate_qr_base64()
    PDF-->>G: sealed_pdf_path, raw_otp, otp_sha256, qr_base64
    G-->>API: final_state

    API->>DB: INSERT CaseMetadata (cero PII) + OneTimeToken (solo otp_sha256)
    DB-->>API: COMMIT OK
    API-->>U: 201 Created (otp_token, qr_code_base64, sha256_hash) [Cache-Control: no-store]
```

### 7.2 Secuencia de Portal Institucional (OTP Único + AuditLog) y Capa Batch

```mermaid
sequenceDiagram
    autonumber
    actor A as Autoridad Receptora (MP / CJM)
    participant P as FastAPI Serving Layer
    participant DB as PostgreSQL / SQLite
    participant FS as Almacén PDF Sellado
    actor C as Cron On-Premise
    participant B as Batch Anonymizer
    actor R as Investigador/a CEIICH

    A->>P: GET /api/v1/portal/expediente/{otp_token} (X-Authority-User, X-Authority-Institution)
    P->>P: candidate_sha256 = SHA256(otp_token)
    P->>DB: SELECT OneTimeToken WHERE token_sha256 == candidate_sha256

    alt Token válido, vigente y no consumido (Primer uso)
        P->>FS: Leer bytes de {case_id}.pdf
        FS-->>P: PDF bytes (Relatoría + Anexo Crudo + SHA-256)
        P->>DB: UPDATE OneTimeToken(is_consumed=true), CaseMetadata(status="CLOSED")
        P->>DB: INSERT AuditLog(action="EXPEDIENTE_DELIVERED_SINGLE_USE", user, ip)
        DB-->>P: COMMIT
        P-->>A: 200 OK (application/pdf, X-Case-SHA256)
    else Intento de reúso del mismo OTP (Segundo uso)
        P->>DB: INSERT AuditLog(action="EXPEDIENTE_DENIED_ALREADY_CONSUMED", user, ip)
        DB-->>P: COMMIT
        P-->>A: 410 Gone (Token invalidado)
    else Token inexistente o alterado
        P->>DB: INSERT AuditLog(action="EXPEDIENTE_DENIED_INVALID_TOKEN", user, ip)
        DB-->>P: COMMIT
        P-->>A: 404 Not Found
    end

    C->>B: python -m batch.anonymize_pipeline
    B->>DB: SELECT CaseMetadata WHERE status == "CLOSED" o OTP expirado
    B->>FS: Eliminar PDF transitorio {case_id}.pdf (Bóveda WORM 0444 queda intacta)
    B->>DB: INSERT CeiichAnalytics (YYYY-MM, municipio limpio, riesgo, LGAMVLV, formato)
    B->>DB: UPDATE CaseMetadata(status="ANONYMIZED", sealed_pdf_path=NULL)
    DB-->>B: COMMIT

    R->>P: GET /api/v1/analytics/summary
    P->>DB: SELECT * FROM CeiichAnalytics
    DB-->>P: Filas 100% desidentificadas
    P-->>R: 200 OK (Métricas agregadas CEIICH)
```

---

## 8. Diagramas de Estados UML

### 8.1 Ciclo de Vida del Expediente y Custodia de Archivos

```mermaid
stateDiagram-v2
    [*] --> CapturaEnMemoria : POST /api/v1/cases/ingest

    state "CapturaEnMemoria (RAM Efímera)" as CapturaEnMemoria
    state "EvidenciaWORM (0444 Solo Lectura Perpetua)" as EvidenciaWORM
    state "SEALED (Expediente Sellado Pendiente de Retiro)" as SEALED
    state "CLOSED (Cerrado Operativamente)" as CLOSED
    state "ANONYMIZED (Desidentificado en Capa Analítica)" as ANONYMIZED

    CapturaEnMemoria --> EvidenciaWORM : ingesta_sellado (O_CREAT + O_EXCL)
    EvidenciaWORM --> SEALED : PDF generado (0600) + Hash OTP registrado

    SEALED --> CLOSED : Canje único exitoso de OTP (200 OK + AuditLog)
    SEALED --> CLOSED : Expiración de TTL detectada por Portal o Batch

    CLOSED --> ANONYMIZED : Ejecución de batch/anonymize_pipeline.py (Purga PDF transitorio e inserta CeiichAnalytics)
    ANONYMIZED --> [*]
```

### 8.2 Ciclo de Vida del Token OTP Dinámico

```mermaid
stateDiagram-v2
    [*] --> EmitidoActivo : generate_single_use_otp() (Solo SHA-256 en BD)

    state "EmitidoActivo (is_consumed = false)" as EmitidoActivo
    state "ConsumidoInvalidado (is_consumed = true)" as ConsumidoInvalidado
    state "ExpiradoInvalidado (now > expires_at)" as ExpiradoInvalidado

    EmitidoActivo --> ConsumidoInvalidado : 1er GET /portal/expediente/{otp} válido [Entrega PDF + AuditLog]
    EmitidoActivo --> ExpiradoInvalidado : Supera OTP_TTL_MINUTES [HTTP 410 + AuditLog]

    ConsumidoInvalidado --> ConsumidoInvalidado : Reintento de uso [HTTP 410 Gone + AuditLog]
    ExpiradoInvalidado --> ExpiradoInvalidado : Intento tardío [HTTP 410 Gone + AuditLog]
```

---

## 9. Diagrama de Comunicaciones UML

Muestra la topología estructural de enlaces entre objetos colaboradores y la **numeración jerárquica de mensajes** durante el procesamiento de un caso, evidenciando cómo [`ContextWindowManager`](../app/core/context_manager.py#L97-L185) impide el paso del testimonio crudo hacia los servidores de marco jurídico y directorio.

```mermaid
flowchart TD
    CLIENT[":DispositivoUsuaria"]
    SPEED[":SpeedRouter"]
    WF[":CaseWorkflow (StateGraph)"]
    CTX[":ContextWindowManager"]
    BRIDGE[":MCPStdioBridge"]
    CUST[":MCPCustodia"]
    JUR[":MCPMarcoJuridico"]
    DIR[":MCPDirectorio"]
    LLM[":LLMProvider"]
    PDF[":PDFGenerator & :Security"]
    DB[(":SessionSQLAlchemy")]

    CLIENT -- "1: POST /ingest(raw_testimony, municipality)" --> SPEED
    SPEED -- "1.1: invoke(initial_state)" --> WF
    WF -. "1.12: return final_state" .-> SPEED

    WF -- "1.2: slice_state_for_node() / 1.5: enforce_prompt_budget() / 1.7: build_mcp_payload()" --> CTX

    WF -- "1.3: call_mcp_tool(custodia) / 1.8: call_mcp_tool(juridico, directorio)" --> BRIDGE

    BRIDGE -- "1.3.1: hash_evidence(text)" --> CUST
    BRIDGE -- "1.3.2: store_immutable_evidence(text, sha256)" --> CUST
    BRIDGE -- "1.8.1: get_legal_context(violence_types) [CERO PII]" --> JUR
    BRIDGE -- "1.6 [si critico] y 1.8.2: get_care_route(municipality, risk_level) [CERO PII]" --> DIR

    WF -- "1.5.1: assess_risk() / 1.7.1: extract_facts() / 1.9: verify_hallucinations()" --> LLM

    WF -- "1.10: generate_case_pdf() / 1.11: generate_single_use_otp() + generate_qr_base64()" --> PDF

    SPEED -- "1.13: add(CaseMetadata, OneTimeToken) y commit()" --> DB
```
