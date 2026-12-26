FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/agent_service
COPY agent_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY requirements.txt /tmp/scraper-requirements.txt
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN pip install --no-cache-dir -r /tmp/scraper-requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends sqlite3 gzip libatomic1 \
    && python -m playwright install-deps chromium \
    && rm -rf /var/lib/apt/lists/*
RUN python -m playwright install --only-shell chromium
COPY --chmod=755 scripts/backup_sqlite.sh /usr/local/bin/backup_sqlite
COPY database/ /srv/database/
COPY providers/ /srv/providers/
COPY brand_profile.example.yaml /srv/
COPY *.py categories.txt locations.txt /srv/
COPY agent_service/*.py ./
COPY agent_service/outreach/*.py ./outreach/
COPY agent_service/static/ ./static/
RUN mkdir -p /data && chown 1000:1000 /data
USER 1000:1000
ENV DATABASE_URL=sqlite:////data/db.sqlite3
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
