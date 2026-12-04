FROM python:3.12-slim AS build
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir 'aio-pika==9.6.2' 'fastapi==0.165.0' 'uvicorn==0.55.0'

FROM python:3.12-slim
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY common/ common/
COPY notifier/ notifier/
RUN useradd --system --uid 10001 app && chown app /app
USER app
EXPOSE 8001
CMD ["uvicorn", "notifier.main:app", "--host", "0.0.0.0", "--port", "8001"]
