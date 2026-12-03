"""
Generador de Expediente PDF con Cadena de Custodia Digital (app/services/pdf_generator.py).
Construye mediante ReportLab:
1. Relatoría Estructurada validada contra alucinaciones.
2. Encuadre Jurídico LGAMVLV y Código de Formato (F-CON-01 / F-DEN-02).
3. Ruta Crítica y Asistencial focalizada.
4. ANEXO OBLIGATORIO con el testimonio crudo original íntegro + Hash SHA-256 + Stub NOM-151.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


def _safe(text: Any) -> str:
    """Escapa caracteres XML/HTML para inserción segura en Paragraphs de ReportLab."""
    return escape(str(text or "")).replace("\n", "<br/>")


def generate_case_pdf(
    output_dir: Path,
    case_id: str,
    raw_testimony: str,
    sha256_hash: str,
    nom151_stamp: dict[str, Any],
    municipality: str,
    risk_level: str,
    emergency_alert: bool,
    triage_rationale: str,
    extracted_facts: dict[str, Any],
    legal_context: dict[str, Any],
    care_route: dict[str, Any],
    hallucination_verified: bool,
    hallucination_notes: str,
) -> Path:
    """Genera el PDF sellado en `output_dir/{case_id}.pdf` con permisos restringidos 0600."""
    output_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = output_dir / f"{case_id}.pdf"

    doc = SimpleDocTemplate(
        str(pdf_path),
        pagesize=LETTER,
        leftMargin=2.0 * cm,
        rightMargin=2.0 * cm,
        topMargin=1.8 * cm,
        bottomMargin=1.8 * cm,
        title=f"Expediente Ruta Critica CEIICH-UNAM {case_id}",
        author="Sistema Automatizado CEIICH-UNAM (Cadena de Custodia Digital)",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "CeiichTitle",
        parent=styles["Heading1"],
        fontSize=14,
        leading=18,
        textColor=colors.HexColor("#1B365D"),
        spaceAfter=6,
    )
    section_style = ParagraphStyle(
        "CeiichSection",
        parent=styles["Heading2"],
        fontSize=11,
        leading=14,
        textColor=colors.HexColor("#2C5282"),
        spaceBefore=10,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "CeiichBody",
        parent=styles["BodyText"],
        fontSize=9.5,
        leading=13,
        spaceAfter=5,
    )
    mono_style = ParagraphStyle(
        "CeiichMono",
        parent=styles["Code"],
        fontName="Courier",
        fontSize=8.5,
        leading=11,
        backColor=colors.HexColor("#F7FAFC"),
        borderPadding=6,
        spaceAfter=6,
    )
    alert_style = ParagraphStyle(
        "CeiichAlert",
        parent=styles["BodyText"],
        fontSize=10,
        leading=13,
        textColor=colors.HexColor("#742A2A"),
        backColor=colors.HexColor("#FED7D7"),
        borderPadding=8,
        spaceAfter=8,
    )

    story: list[Any] = []
    generated_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    applicable_format = legal_context.get("applicable_format", "F-DEN-02")

    # Cabecera Institucional
    story.append(
        Paragraph(
            "CEIICH - UNAM | EXPEDIENTE DE RUTA CRÍTICA Y CADENA DE CUSTODIA DIGITAL",
            title_style,
        )
    )
    story.append(
        Paragraph(
            "Documento emitido para prevenir la revictimización institucional conforme a la LGAMVLV.",
            body_style,
        )
    )
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#CBD5E0")))
    story.append(Spacer(1, 8))

    summary_table = Table(
        [
            ["Folio Único:", case_id, "Formato Institucional:", applicable_format],
            ["Municipio / Zona:", municipality, "Nivel de Riesgo:", risk_level.upper()],
            ["Emisión UTC:", generated_utc, "Verificación IA:", "VALIDADA" if hallucination_verified else "REVISIÓN MANUAL"],
        ],
        colWidths=[3.5 * cm, 5.5 * cm, 4.0 * cm, 4.5 * cm],
    )
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#EDF2F7")),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E0")),
                ("PADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(summary_table)
    story.append(Spacer(1, 8))

    if emergency_alert:
        story.append(
            Paragraph(
                "<b>ALERTA CRÍTICA / RIESGO FEMINICIDA ACTIVO:</b> Se requiere intervención policial/médica "
                "inmediata (911), valoración urgente NOM-046 y otorgamiento de Orden de Protección de Emergencia "
                "(Arts. 27-34 Ter LGAMVLV). Queda estrictamente PROHIBIDA cualquier conciliación con el agresor.",
                alert_style,
            )
        )

    # 1. Triaje y Relatoría Estructurada
    story.append(Paragraph("1. Valoración de Riesgo y Relatoría Estructurada de Hechos", section_style))
    story.append(Paragraph(f"<b>Dictamen de Triaje:</b> {_safe(triage_rationale)}", body_style))
    story.append(Paragraph(f"<b>Tiempo reportado:</b> {_safe(extracted_facts.get('tiempo'))}", body_style))
    story.append(Paragraph(f"<b>Lugar reportado:</b> {_safe(extracted_facts.get('lugar'))}", body_style))
    story.append(Paragraph(f"<b>Modo / Síntesis fáctica sin inferencias:</b> {_safe(extracted_facts.get('modo'))}", body_style))
    story.append(
        Paragraph(
            f"<b>Control Anti-Alucinaciones:</b> {_safe(hallucination_notes)}",
            body_style,
        )
    )

    # 2. Encuadre Jurídico LGAMVLV
    story.append(Paragraph("2. Encuadre Normativo Preliminar (LGAMVLV)", section_style))
    fmt_details = legal_context.get("format_details", {})
    story.append(
        Paragraph(
            f"<b>Formato Aplicable ({_safe(applicable_format)}):</b> {_safe(fmt_details.get('title'))} — "
            f"{_safe(fmt_details.get('legal_scope'))}",
            body_style,
        )
    )
    for item in legal_context.get("matched_violence_types", []):
        arts = ", ".join(item.get("articles", []))
        story.append(
            Paragraph(
                f"• <b>{_safe(item.get('label'))} ({_safe(arts)}):</b> {_safe(item.get('description'))}",
                body_style,
            )
        )

    # 3. Ruta Crítica y Asistencial
    story.append(Paragraph("3. Ruta Crítica y Asistencial Focalizada", section_style))
    story.append(Paragraph(f"<b>Prioridad:</b> {_safe(care_route.get('priority_banner'))}", body_style))
    institutions = care_route.get("institutions", {})
    for category_label, category_key in (
        ("Centros de Salud (NOM-046)", "health_centers"),
        ("Atención Psicológica", "psychological_support"),
        ("Centro de Justicia para las Mujeres (CJM)", "cjm"),
        ("Fiscalías Especializadas", "fiscalias"),
    ):
        for inst in institutions.get(category_key, []):
            story.append(
                Paragraph(
                    f"• <b>{_safe(category_label)} — {_safe(inst.get('name'))}:</b> "
                    f"{_safe(inst.get('address'))} | Tel: {_safe(inst.get('phone'))}",
                    body_style,
                )
            )

    # Salto de página hacia el Anexo Obligatorio de Cadena de Custodia
    story.append(PageBreak())
    story.append(
        Paragraph(
            "ANEXO OBLIGATORIO — EVIDENCIA ORIGINAL ÍNTEGRA Y CADENA DE CUSTODIA DIGITAL",
            title_style,
        )
    )
    story.append(
        Paragraph(
            "El siguiente texto corresponde literalmente, byte por byte, a la declaración original capturada "
            "ANTES de cualquier procesamiento por modelos de inteligencia artificial.",
            body_style,
        )
    )
    story.append(Spacer(1, 6))
    story.append(Paragraph("<b>Testimonio Crudo Original Íntegro:</b>", section_style))
    story.append(Paragraph(_safe(raw_testimony), mono_style))

    story.append(Paragraph("<b>Sello Criptográfico de Integridad (SHA-256):</b>", section_style))
    story.append(Paragraph(f"SHA-256: {_safe(sha256_hash)}", mono_style))

    story.append(Paragraph("<b>Constancia Stub de Conservación (NOM-151-SCFI-2016):</b>", section_style))
    nom_summary = (
        f"Norma: {nom151_stamp.get('standard')}\n"
        f"Autoridad TSA: {nom151_stamp.get('tsa_authority')}\n"
        f"OID Política: {nom151_stamp.get('policy_oid')}\n"
        f"Número de Serie: {nom151_stamp.get('serial_number')}\n"
        f"Estampado UTC: {nom151_stamp.get('gen_time_utc')}\n"
        f"Estado: {nom151_stamp.get('status')}"
    )
    story.append(Paragraph(_safe(nom_summary), mono_style))

    doc.build(story)
    os.chmod(pdf_path, 0o600)
    return pdf_path
