FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Instalar utilidades mínimas de red/salud sin librerías gráficas pesadas
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Crear usuario no privilegiado para ejecución on-premise segura
RUN groupadd -r ceiich && useradd -r -g ceiich -d /app -s /sbin/nologin ceiich

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY app ./app
COPY mcp_servers ./mcp_servers
COPY batch ./batch
COPY tests ./tests

# Preparar volúmenes locales para bóveda inmutable y expedientes sellados
RUN mkdir -p /app/storage/immutable_vault /app/storage/sealed_pdfs && \
    chown -R ceiich:ceiich /app

USER ceiich

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
