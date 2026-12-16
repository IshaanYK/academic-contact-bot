FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8765

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml alembic.ini ./
COPY alembic ./alembic
COPY academic_bot ./academic_bot

RUN pip install --no-cache-dir --no-deps .

EXPOSE 8765

CMD ["sh", "-c", "alembic upgrade head && uvicorn academic_bot.app:app --host 0.0.0.0 --port ${PORT:-8765}"]
