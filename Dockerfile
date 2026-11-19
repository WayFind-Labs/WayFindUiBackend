FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir uv && uv sync --locked --no-dev

EXPOSE 10000
CMD ["sh", "-c", "set -eu; if [ -n \"${AGENT_HOSTPORT:-}\" ]; then export AGENT_SERVICE_URL=\"http://${AGENT_HOSTPORT}\"; fi; python -m db.migrate; exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
