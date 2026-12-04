FROM python:3.12-slim AS build
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir 'aio-pika==9.6.2' 'SQLAlchemy==2.0.58' 'asyncpg==0.32.0'

FROM python:3.12-slim
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY common/ common/
COPY worker/ worker/
RUN useradd --system --uid 10001 app && chown app /app
USER app
CMD ["python", "-m", "worker.main"]
