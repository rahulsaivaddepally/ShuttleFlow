FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=5006 \
    DB_PATH=/data/operations.db

RUN groupadd --system transitnexus && useradd --system --gid transitnexus transitnexus
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY service_utils.py app.py ./
RUN mkdir -p /data && chown -R transitnexus:transitnexus /app /data

USER transitnexus
VOLUME ["/data"]
EXPOSE 5006

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5006/health', timeout=3)" || exit 1

CMD ["python", "app.py"]
