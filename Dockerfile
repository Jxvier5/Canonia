# Canonia — imagen ligera (Python 3.12 slim). Stateless: sin base de datos ni volúmenes obligatorios.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    RULES_PATH=rules/default_rules.json

WORKDIR /app

# Dependencias primero (aprovecha la caché de capas)
COPY requirements.txt .
RUN pip install -r requirements.txt

# Código, ruleset y lotes de ejemplo
COPY app ./app
COPY rules ./rules
COPY sample_data ./sample_data

# Ejecutar sin privilegios de root
RUN useradd --create-home --shell /usr/sbin/nologin canonia && chown -R canonia /app
USER canonia

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
