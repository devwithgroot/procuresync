FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY migrations ./migrations
COPY scripts/start.sh ./scripts/start.sh

RUN useradd --create-home --uid 10001 appuser && chmod +x scripts/start.sh
USER appuser

EXPOSE 8000
# Render (and others) inject PORT; default to 8000 locally.
CMD ["./scripts/start.sh"]
