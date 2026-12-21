# Build from repository root so standalone HTML5/CSS3 frontend/ assets are included:
#   docker build -f services/journey_service/Dockerfile -t transitnexus-journey-service:latest .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=5005 \
    DB_PATH=/data/journey.db \
    FRONTEND_DIR=/app/frontend

RUN groupadd --system transitnexus && useradd --system --gid transitnexus transitnexus
WORKDIR /app

COPY services/journey_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/journey_service/service_utils.py services/journey_service/app.py ./
COPY frontend/ /app/frontend/
RUN mkdir -p /data && chown -R transitnexus:transitnexus /app /data

USER transitnexus
VOLUME ["/data"]
EXPOSE 5005

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5005/health', timeout=3)" || exit 1

CMD ["python", "app.py"]
