FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1

RUN pip install --no-cache-dir uv \
    && groupadd --gid 10001 botuser \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin botuser

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN uv pip install --no-cache . \
    && mkdir -p /app/data \
    && chown -R botuser:botuser /app

USER botuser

EXPOSE 8080

CMD ["server-analytics"]
