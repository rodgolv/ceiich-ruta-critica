"""
Punto de entrada FastAPI — Backend MVP Ruta Crítica y Asistencial (CEIICH - UNAM).
Configura logging Cero-PII, inicializa persistencia y monta las capas Speed y Serving.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.serving import router as serving_router
from app.api.speed import router as speed_router
from app.core.config import get_settings
from app.core.logging_security import configure_zero_pii_logging
from app.db.session import init_db


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_zero_pii_logging(settings.log_level)
    settings.resolved_vault_dir.mkdir(parents=True, exist_ok=True)
    settings.resolved_pdf_dir.mkdir(parents=True, exist_ok=True)
    init_db()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    configure_zero_pii_logging(settings.log_level)

    application = FastAPI(
        title=settings.app_name,
        version="1.0.0-mvp",
        description=(
            "Backend on-premise de Ruta Crítica y Asistencial para mujeres en situación de violencia "
            "(CEIICH - UNAM). Preserva cadena de custodia digital y previene revictimización."
        ),
        lifespan=lifespan,
    )

    @application.exception_handler(RequestValidationError)
    async def sanitized_validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Elimina cualquier campo `input` del error 422 para nunca reflejar ni registrar testimonios."""
        clean_errors = [
            {
                "loc": err.get("loc"),
                "msg": err.get("msg"),
                "type": err.get("type"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": clean_errors},
            headers={"Cache-Control": "no-store"},
        )

    @application.get("/health", tags=["Infraestructura On-Premise"])
    def healthcheck() -> dict[str, str | bool]:
        cfg = get_settings()
        return {
            "status": "ok",
            "service": cfg.app_name,
            "mock_llm": cfg.mock_llm,
        }

    application.include_router(speed_router)
    application.include_router(serving_router)
    return application


app = create_app()
