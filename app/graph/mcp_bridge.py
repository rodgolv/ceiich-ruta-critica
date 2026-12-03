"""
Cliente puente MCP sobre stdio (app/graph/mcp_bridge.py).
Ejecuta cada servidor MCP en un subproceso aislado del sistema operativo para que
el grafo de LangGraph nunca toque directamente archivos de evidencia ni catálogos.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.core.config import PROJECT_ROOT, get_settings
from app.core.context_manager import ContextWindowManager

SERVER_SCRIPTS: dict[str, Path] = {
    "mcp_custodia": PROJECT_ROOT / "mcp_servers" / "mcp_custodia" / "server.py",
    "mcp_marco_juridico": PROJECT_ROOT / "mcp_servers" / "mcp_marco_juridico" / "server.py",
    "mcp_directorio": PROJECT_ROOT / "mcp_servers" / "mcp_directorio" / "server.py",
}

# Registro en memoria (SOLO nombres de llaves, CERO valores/PII) para auditoría técnica y tests
_MCP_TELEMETRY_TRACE: list[dict[str, Any]] = []


def get_mcp_telemetry_trace() -> list[dict[str, Any]]:
    """Devuelve copia de las trazas estructurales (sin valores ni PII) de llamadas MCP."""
    return list(_MCP_TELEMETRY_TRACE)


def clear_mcp_telemetry_trace() -> None:
    """Limpia el buffer de telemetría estructural (útil en suites de pruebas)."""
    _MCP_TELEMETRY_TRACE.clear()


async def _invoke_mcp_tool_async(
    caller_node: str,
    server_name: str,
    tool_name: str,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Lanza el subproceso MCP correspondiente vía stdio e invoca la herramienta aislada."""
    if server_name not in SERVER_SCRIPTS:
        raise ValueError(f"Servidor MCP desconocido: {server_name}")

    # Validar frontera de contexto ANTES de serializar argumentos hacia el subproceso
    safe_args = ContextWindowManager.build_mcp_payload(
        caller_node=caller_node,
        server_name=server_name,
        tool_name=tool_name,
        candidate_args=arguments,
    )

    settings = get_settings()
    child_env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(PROJECT_ROOT),
        "PYTHONUNBUFFERED": "1",
        "IMMUTABLE_VAULT_DIR": str(settings.resolved_vault_dir),
        "NOM151_TSA_AUTHORITY": settings.nom151_tsa_authority,
    }

    server_params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPTS[server_name])],
        env=child_env,
    )

    _MCP_TELEMETRY_TRACE.append(
        {
            "caller_node": caller_node,
            "server": server_name,
            "tool": tool_name,
            "arg_keys": sorted(safe_args.keys()),
        }
    )

    tool_error: str | None = None
    parsed_payload: dict[str, Any] | None = None

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments=safe_args)

            if getattr(result, "isError", False):
                tool_error = " | ".join(
                    getattr(block, "text", str(block)) for block in result.content
                )
            else:
                structured = getattr(result, "structuredContent", None)
                if isinstance(structured, dict):
                    if "result" in structured and isinstance(structured["result"], dict) and len(structured) == 1:
                        parsed_payload = structured["result"]
                    else:
                        parsed_payload = structured
                else:
                    for block in result.content:
                        text_payload = getattr(block, "text", None)
                        if text_payload:
                            candidate = json.loads(text_payload)
                            if isinstance(candidate, dict):
                                parsed_payload = candidate
                                break

    if tool_error is not None:
        if "Violación de inmutabilidad WORM" in tool_error:
            raise FileExistsError(
                f"Error en herramienta MCP {server_name}.{tool_name}: {tool_error}"
            )
        raise RuntimeError(f"Error en herramienta MCP {server_name}.{tool_name}: {tool_error}")

    if parsed_payload is None:
        raise RuntimeError(f"Respuesta vacía o no estructurada desde {server_name}.{tool_name}")

    return parsed_payload


def call_mcp_tool(
    caller_node: str,
    server_name: str,
    tool_name: str,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    """Wrapper síncrono seguro (compatible dentro y fuera de un event loop activo de FastAPI)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_invoke_mcp_tool_async(caller_node, server_name, tool_name, arguments))

    # Si ya existe un loop corriendo en el hilo actual, ejecutar en un hilo trabajador limpio
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            asyncio.run,
            _invoke_mcp_tool_async(caller_node, server_name, tool_name, arguments),
        )
        return future.result()
