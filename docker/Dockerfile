FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    YINZHENG_HOST=0.0.0.0 \
    YINZHENG_PORT=8000 \
    YINZHENG_DATA=/app/data \
    YINZHENG_RUNS_DB=/app/data/runs.sqlite3

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt

COPY app ./app
COPY data ./data
COPY web ./web

RUN useradd --system --uid 10001 --create-home yinzheng \
    && chown -R yinzheng:yinzheng /app/data

USER yinzheng

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
