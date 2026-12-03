"""
Gestor de Ventana de Contexto y Mínimo Privilegio entre Nodos (app/core/context_manager.py).

Garantiza dos invariantes arquitectónicas estrictas:
1. Presupuesto de tokens por nodo de LangGraph.
2. Cero propagación de historial de conversación completo: cada nodo y cada herramienta MCP
   recibe exclusivamente una proyección (State Slice) con las llaves estrictamente necesarias.
"""

from __future__ import annotations

import math
from typing import Any, Mapping


class ContextPolicyViolationError(RuntimeError):
    """Excepción lanzada ante intentos de fuga de estado, historial o exceso no permitido."""


# Llaves prohibidas globalmente: el grafo nunca debe acumular historiales conversacionales
FORBIDDEN_HISTORY_KEYS: frozenset[str] = frozenset(
    {
        "messages",
        "chat_history",
        "conversation_history",
        "full_history",
    }
)

# Presupuesto máximo de tokens de entrada al LLM por nodo (0 = nodo determinista sin LLM)
NODE_TOKEN_BUDGETS: dict[str, int] = {
    "ingesta_sellado": 0,
    "triaje_riesgo": 1800,
    "protocolo_emergencia": 0,
    "extraccion_hechos": 2400,
    "verificacion_alucinaciones": 2800,
    "empaquetado_qr": 0,
}

# Matriz estricta de llaves del estado permitidas por nodo (Principio de Mínimo Privilegio)
NODE_ALLOWED_KEYS: dict[str, frozenset[str]] = {
    "ingesta_sellado": frozenset({"case_id", "raw_testimony", "municipality"}),
    "triaje_riesgo": frozenset({"case_id", "raw_testimony", "municipality"}),
    # protocolo_emergencia y directorio NUNCA leen raw_testimony
    "protocolo_emergencia": frozenset({"case_id", "municipality", "risk_level", "triage_rationale"}),
    "extraccion_hechos": frozenset(
        {
            "case_id",
            "raw_testimony",
            "municipality",
            "risk_level",
            "hallucination_feedback",
            "retry_count",
        }
    ),
    "verificacion_alucinaciones": frozenset(
        {
            "case_id",
            "raw_testimony",
            "extracted_facts",
            "violence_types",
            "retry_count",
        }
    ),
    "empaquetado_qr": frozenset(
        {
            "case_id",
            "raw_testimony",
            "sha256_hash",
            "nom151_stamp",
            "immutable_vault_ref",
            "municipality",
            "risk_level",
            "emergency_alert",
            "emergency_protocol",
            "triage_rationale",
            "extracted_facts",
            "violence_types",
            "legal_context",
            "care_route",
            "hallucination_verified",
            "hallucination_notes",
            "retry_count",
        }
    ),
}

# Llaves exactas permitidas hacia cada herramienta MCP aislada
MCP_ALLOWED_ARGS: dict[tuple[str, str], frozenset[str]] = {
    ("mcp_custodia", "hash_evidence"): frozenset({"text"}),
    ("mcp_custodia", "store_immutable_evidence"): frozenset({"text", "hash_sha256"}),
    ("mcp_marco_juridico", "get_legal_context"): frozenset({"violence_types"}),
    ("mcp_directorio", "get_care_route"): frozenset({"municipality", "risk_level"}),
}


class ContextWindowManager:
    """Controlador determinista de proyecciones de estado y presupuestos de tokens."""

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Estimador conservador determinista (~4 caracteres por token en español/UTF-8)."""
        if not text:
            return 0
        return max(1, math.ceil(len(text) / 4))

    @classmethod
    def slice_state_for_node(cls, node_name: str, state: Mapping[str, Any]) -> dict[str, Any]:
        """
        Extrae únicamente las llaves autorizadas para `node_name`.
        Lanza ContextPolicyViolationError si el estado contiene llaves de historial conversacional.
        """
        if node_name not in NODE_ALLOWED_KEYS:
            raise ContextPolicyViolationError(f"Nodo desconocido en política de contexto: {node_name}")

        leaked_history = FORBIDDEN_HISTORY_KEYS.intersection(state.keys())
        if leaked_history:
            raise ContextPolicyViolationError(
                f"Prohibido pasar historial conversacional entre nodos. Llaves detectadas: {sorted(leaked_history)}"
            )

        allowed = NODE_ALLOWED_KEYS[node_name]
        return {k: state[k] for k in allowed if k in state}

    @classmethod
    def enforce_prompt_budget(cls, node_name: str, text_segment: str) -> tuple[str, dict[str, int | bool]]:
        """
        Aplica el presupuesto máximo de tokens de entrada para el prompt efímero del LLM.
        NOTA: Jamás altera el testimonio crudo sellado en el estado ni en la bóveda WORM.
        """
        if node_name not in NODE_TOKEN_BUDGETS:
            raise ContextPolicyViolationError(f"Nodo sin presupuesto registrado: {node_name}")

        budget = NODE_TOKEN_BUDGETS[node_name]
        if budget <= 0:
            raise ContextPolicyViolationError(
                f"El nodo '{node_name}' tiene presupuesto LLM=0 y no tiene permiso para invocar modelos generativos."
            )

        estimated = cls.estimate_tokens(text_segment)
        if estimated <= budget:
            return text_segment, {
                "budget_tokens": budget,
                "used_tokens": estimated,
                "truncated_for_llm": False,
            }

        max_chars = budget * 4
        bounded_text = text_segment[:max_chars]
        return bounded_text, {
            "budget_tokens": budget,
            "used_tokens": budget,
            "truncated_for_llm": True,
        }

    @classmethod
    def build_mcp_payload(
        cls,
        caller_node: str,
        server_name: str,
        tool_name: str,
        candidate_args: Mapping[str, Any],
    ) -> dict[str, Any]:
        """
        Valida y filtra estrictamente los argumentos antes de cruzar la frontera hacia un servidor MCP.
        Impide estructuralmente enviar `raw_testimony` a `mcp_directorio` o `mcp_marco_juridico`.
        """
        key = (server_name, tool_name)
        if key not in MCP_ALLOWED_ARGS:
            raise ContextPolicyViolationError(f"Herramienta MCP no registrada en política: {server_name}.{tool_name}")

        if server_name == "mcp_custodia" and caller_node != "ingesta_sellado":
            raise ContextPolicyViolationError(
                f"Solo 'ingesta_sellado' puede invocar mcp_custodia (intento desde '{caller_node}')."
            )

        allowed_args = MCP_ALLOWED_ARGS[key]
        extra_keys = set(candidate_args.keys()) - allowed_args
        if extra_keys:
            raise ContextPolicyViolationError(
                f"Bloqueo de fuga de contexto hacia {server_name}.{tool_name}: argumentos no autorizados {sorted(extra_keys)}"
            )

        missing_keys = allowed_args - set(candidate_args.keys())
        if missing_keys:
            raise ContextPolicyViolationError(
                f"Faltan argumentos requeridos para {server_name}.{tool_name}: {sorted(missing_keys)}"
            )

        return {k: candidate_args[k] for k in allowed_args}
