"""
Construcción y compilación determinista del StateGraph de LangGraph (app/graph/workflow.py).
"""

from __future__ import annotations

from typing import Literal
from langgraph.graph import END, START, StateGraph

from app.graph.nodes import (
    empaquetado_qr,
    extraccion_hechos,
    ingesta_sellado,
    protocolo_emergencia,
    triaje_riesgo,
    verificacion_alucinaciones,
)
from app.graph.state import CaseState

MAX_HALLUCINATION_RETRIES = 2


def route_after_triage(
    state: CaseState,
) -> Literal["protocolo_emergencia", "extraccion_hechos"]:
    """Arista condicional tras `triaje_riesgo`: activa alerta inmediata si el riesgo es crítico."""
    if state.get("risk_level") == "critico":
        return "protocolo_emergencia"
    return "extraccion_hechos"


def route_after_verification(
    state: CaseState,
) -> Literal["extraccion_hechos", "empaquetado_qr"]:
    """
    Arista condicional tras `verificacion_alucinaciones`:
    Si detecta inconsistencias, regresa a `extraccion_hechos` (máximo 2 reintentos).
    """
    if state.get("hallucination_verified", False):
        return "empaquetado_qr"

    # retry_count se incrementa a 1 en el primer fallo y a 2 en el segundo fallo (máx. 2 reintentos)
    if state.get("retry_count", 0) <= MAX_HALLUCINATION_RETRIES:
        return "extraccion_hechos"

    return "empaquetado_qr"


def build_case_workflow():
    """Compila el grafo determinista de Ruta Crítica y Cadena de Custodia Digital."""
    graph = StateGraph(CaseState)

    graph.add_node("ingesta_sellado", ingesta_sellado)
    graph.add_node("triaje_riesgo", triaje_riesgo)
    graph.add_node("protocolo_emergencia", protocolo_emergencia)
    graph.add_node("extraccion_hechos", extraccion_hechos)
    graph.add_node("verificacion_alucinaciones", verificacion_alucinaciones)
    graph.add_node("empaquetado_qr", empaquetado_qr)

    graph.add_edge(START, "ingesta_sellado")
    graph.add_edge("ingesta_sellado", "triaje_riesgo")

    graph.add_conditional_edges(
        "triaje_riesgo",
        route_after_triage,
        {
            "protocolo_emergencia": "protocolo_emergencia",
            "extraccion_hechos": "extraccion_hechos",
        },
    )
    graph.add_edge("protocolo_emergencia", "extraccion_hechos")
    graph.add_edge("extraccion_hechos", "verificacion_alucinaciones")

    graph.add_conditional_edges(
        "verificacion_alucinaciones",
        route_after_verification,
        {
            "extraccion_hechos": "extraccion_hechos",
            "empaquetado_qr": "empaquetado_qr",
        },
    )
    graph.add_edge("empaquetado_qr", END)

    return graph.compile()


case_workflow = build_case_workflow()
