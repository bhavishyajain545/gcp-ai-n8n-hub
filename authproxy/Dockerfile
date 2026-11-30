FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "starlette>=0.46" "uvicorn>=0.34" "httpx>=0.28"
COPY app.py .
ENV PYTHONUNBUFFERED=1
USER 1000
# 127.0.0.1 only: a sidecar for the n8n container in the same pod, unreachable from the rest of the cluster
CMD ["uvicorn", "app:app", "--host", "127.0.0.1", "--port", "8099", "--no-access-log"]
